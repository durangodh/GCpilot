import numpy as np
from cereal import car
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.controls.lib.drive_helpers import CONTROL_N
from openpilot.common.pid import PIDController
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.controls.ntune import ntune_scc_get

CONTROL_N_T_IDX = ModelConstants.T_IDXS[:CONTROL_N]

LongCtrlState = car.CarControl.Actuators.LongControlState

# neokii: the car delivers less braking than requested by a varying amount (0.16-0.48 m/s^2 in stop-and-go),
# which decides how close it stops behind the lead. Compare the request from the actuator delay ago with
# the measured accel and add the missing braking. Hyundai only: measured there, and the cars with a longitudinal
# integrator (kiV) or their own accel PID in the car controller (Toyota) already close this loop.
BRAKE_COMP_KI = 0.5     # 1/s
BRAKE_COMP_MAX = 0.5    # m/s^2
BRAKE_COMP_DECAY = 1.0  # m/s^2 per s when not braking
BRAKE_COMP_MIN_SPEED = 0.5  # m/s


def long_control_state_trans(CP, active, long_control_state, v_ego, should_stop, brake_pressed, cruise_standstill, lead=None):
  starting_condition = (not should_stop and
                        not cruise_standstill and
                        not brake_pressed)

  # neokii: don't start until the lead is moving away
  if lead is not None and lead.status:
    starting_condition = starting_condition and lead.vLeadK > 0.2 and lead.dRel > 4.

  # neokii: kick off with startAccel until the car moves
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

  def reset(self):
    self.pid.reset()
    self.brake_comp = 0.0
    self.a_target_hist = []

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

  def update(self, active, CS, a_target, should_stop, accel_limits, lead=None):
    """Update longitudinal control. This updates the state machine and runs a PID loop"""
    self.pid.neg_limit = accel_limits[0]
    self.pid.pos_limit = accel_limits[1]

    self.long_control_state = long_control_state_trans(self.CP, active, self.long_control_state, CS.vEgo, should_stop,
                                                       CS.brakePressed, CS.cruiseState.standstill, lead)
    if self.long_control_state == LongCtrlState.off:
      self.reset()
      output_accel = 0.

    elif self.long_control_state == LongCtrlState.stopping:
      output_accel = self.last_output_accel
      if output_accel > self.CP.stopAccel:
        output_accel = min(output_accel, 0.0)
        # TODO: can we just go straight to stopAccel?
        output_accel -= 1.0 * DT_CTRL  # m/s^2/s while trying to stop
      self.reset()

    elif self.long_control_state == LongCtrlState.starting:
      output_accel = self.CP.startAccel
      self.reset()

    else:  # LongCtrlState.pid
      error = a_target - CS.aEgo
      output_accel = self.pid.update(error, speed=CS.vEgo,
                                     feedforward=a_target)
      output_accel -= self.update_brake_comp(CS, a_target)

    self.last_output_accel = np.clip(output_accel, accel_limits[0], accel_limits[1])
    return self.last_output_accel
