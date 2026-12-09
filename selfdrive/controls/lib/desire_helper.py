import time

from cereal import log
from openpilot.common.constants import CV
from openpilot.common.realtime import DT_MDL

LaneChangeState = log.LaneChangeState
LaneChangeDirection = log.LaneChangeDirection

LANE_CHANGE_SPEED_MIN = 50 * CV.KPH_TO_MS  # AutoLaneChangeSpeed default
LANE_CHANGE_TIME_MAX = 10.
# GC pilot: blinker lane change on the phone ROM
#  LaneChangeEnabled      off: no lane change
#  AutoLaneChangeSpeed    km/h, below it the blinker does not start one (default 50, g_blinker)
#  AutoLaneChangeEnabled  how it starts: 0 a nudge of the wheel toward the blinker, 1 by itself (auto)
#  AutoLaneChangeTimer    auto only: 1..5 starts 0.1 / 0.5 / 1.0 / 1.5 / 2.0 s after the blinker (0: 1.0 s)
# Which side may be entered (s20/controls/lane_side.py): the model must see a lane or road edge room of 2.5 m there,
# else neither the nudge nor the auto start moves; with BSD (held 2 s) the auto start waits and a nudge toward the
# blinker overrides it; the auto start goes as soon as the side opens after its wait, once per blinker.
AUTO_LCA_START_TIME = 1.0
AUTO_TIMER_S = (0.0, 0.1, 0.5, 1.0, 1.5, 2.0)

DESIRES = {
  LaneChangeDirection.none: {
    LaneChangeState.off: log.Desire.none,
    LaneChangeState.preLaneChange: log.Desire.none,
    LaneChangeState.laneChangeStarting: log.Desire.none,
    LaneChangeState.laneChangeFinishing: log.Desire.none,
  },
  LaneChangeDirection.left: {
    LaneChangeState.off: log.Desire.none,
    LaneChangeState.preLaneChange: log.Desire.none,
    LaneChangeState.laneChangeStarting: log.Desire.laneChangeLeft,
    LaneChangeState.laneChangeFinishing: log.Desire.laneChangeLeft,
  },
  LaneChangeDirection.right: {
    LaneChangeState.off: log.Desire.none,
    LaneChangeState.preLaneChange: log.Desire.none,
    LaneChangeState.laneChangeStarting: log.Desire.laneChangeRight,
    LaneChangeState.laneChangeFinishing: log.Desire.laneChangeRight,
  },
}


from s20.controls.lane_side import LaneSides


def _read_settings():
  from s20.navi import params_extra
  return {k: params_extra.get_int(k) for k in ("LaneChangeEnabled", "AutoLaneChangeEnabled", "AutoLaneChangeTimer",
                                               "AutoLaneChangeSpeed")}


class DesireHelper:
  def __init__(self):
    self.lane_change_state = LaneChangeState.off
    self.lane_change_direction = LaneChangeDirection.none
    self.lane_change_timer = 0.0
    self.lane_change_ll_prob = 1.0
    self.keep_pulse_timer = 0.0
    self.prev_one_blinker = False
    self.prev_steering_pressed = False
    self.steering_pressed = False
    self.desire = log.Desire.none

    self.lane_change_enabled = True
    self.auto_lane_change_enabled = False
    self.auto_timer_s = 0.0
    self.lane_change_speed_min = LANE_CHANGE_SPEED_MIN
    self.last_settings = -10.
    self.lane_change_wait_timer = 0.0   # since the blinker, for AutoLaneChangeTimer
    self.prev_lane_change = False       # the auto start started one for this blinker
    self.sides = LaneSides()

  def read_settings(self):
    try:
      cfg = _read_settings()
    except Exception:
      return
    self.lane_change_enabled = bool(cfg["LaneChangeEnabled"])
    self.auto_lane_change_enabled = bool(cfg["AutoLaneChangeEnabled"])
    self.auto_timer_s = AUTO_TIMER_S[max(0, min(5, int(cfg["AutoLaneChangeTimer"])))]
    self.lane_change_speed_min = cfg["AutoLaneChangeSpeed"] * CV.KPH_TO_MS

  def update(self, carstate, lateral_active, lane_change_prob, model_data=None):
    now = time.monotonic()
    if now - self.last_settings > 1.0:
      self.last_settings = now
      self.read_settings()

    v_ego = carstate.vEgo
    one_blinker = carstate.leftBlinker != carstate.rightBlinker
    below_lane_change_speed = v_ego < self.lane_change_speed_min
    self.sides.update(model_data, carstate)

    # upstream 8201ea4: only count steering presses that start after engaging
    self.steering_pressed = lateral_active and carstate.steeringPressed and (self.steering_pressed or not self.prev_steering_pressed)
    self.prev_steering_pressed = carstate.steeringPressed

    if not lateral_active or self.lane_change_timer > LANE_CHANGE_TIME_MAX or not one_blinker or \
       not self.lane_change_enabled:
      self.lane_change_state = LaneChangeState.off
      self.lane_change_direction = LaneChangeDirection.none
      self.prev_lane_change = False
    else:
      torque_applied = self.steering_pressed and \
                       ((carstate.steeringTorque > 0 and self.lane_change_direction == LaneChangeDirection.left) or
                        (carstate.steeringTorque < 0 and self.lane_change_direction == LaneChangeDirection.right))

      # LaneChangeState.off
      if self.lane_change_state == LaneChangeState.off and not self.prev_one_blinker and \
         not below_lane_change_speed and not carstate.brakePressed:
        self.lane_change_direction = LaneChangeDirection.left if carstate.leftBlinker else LaneChangeDirection.right
        self.lane_change_state = LaneChangeState.preLaneChange
        self.lane_change_ll_prob = 1.0
        self.lane_change_wait_timer = 0.0

      # LaneChangeState.preLaneChange
      elif self.lane_change_state == LaneChangeState.preLaneChange:
        self.lane_change_wait_timer += DT_MDL
        side = self.sides.left if self.lane_change_direction == LaneChangeDirection.left else self.sides.right
        auto_wait = (self.auto_timer_s or AUTO_LCA_START_TIME) if self.auto_lane_change_enabled else None

        if below_lane_change_speed:
          self.lane_change_state = LaneChangeState.off
          self.prev_lane_change = False
        elif carstate.brakePressed or self.lane_change_direction == LaneChangeDirection.none:
          pass
        elif (torque_applied and side.available_geom) or \
             (auto_wait is not None and self.lane_change_wait_timer >= auto_wait and not self.prev_lane_change and
              side.available):
          self.lane_change_state = LaneChangeState.laneChangeStarting
          self.prev_lane_change = auto_wait is not None

      # LaneChangeState.laneChangeStarting
      elif self.lane_change_state == LaneChangeState.laneChangeStarting:
        # fade out over .5s
        self.lane_change_ll_prob = max(self.lane_change_ll_prob - 2 * DT_MDL, 0.0)

        # 98% certainty
        if lane_change_prob < 0.02 and self.lane_change_ll_prob < 0.01:
          self.lane_change_state = LaneChangeState.laneChangeFinishing

      # LaneChangeState.laneChangeFinishing
      elif self.lane_change_state == LaneChangeState.laneChangeFinishing:
        # fade in laneline over 1s
        self.lane_change_ll_prob = min(self.lane_change_ll_prob + DT_MDL, 1.0)

        if self.lane_change_ll_prob > 0.99:
          self.lane_change_direction = LaneChangeDirection.none
          if one_blinker:
            self.lane_change_state = LaneChangeState.preLaneChange
          else:
            self.lane_change_state = LaneChangeState.off
            self.prev_lane_change = False

    if self.lane_change_state in (LaneChangeState.off, LaneChangeState.preLaneChange):
      self.lane_change_timer = 0.0
    else:
      self.lane_change_timer += DT_MDL


    self.prev_one_blinker = one_blinker

    self.desire = DESIRES[self.lane_change_direction][self.lane_change_state]

    # Send keep pulse once per second during LaneChangeStart.preLaneChange
    if self.lane_change_state in (LaneChangeState.off, LaneChangeState.laneChangeStarting):
      self.keep_pulse_timer = 0.0
    elif self.lane_change_state == LaneChangeState.preLaneChange:
      self.keep_pulse_timer += DT_MDL
      if self.keep_pulse_timer > 1.0:
        self.keep_pulse_timer = 0.0
      elif self.desire in (log.Desire.keepLeft, log.Desire.keepRight):
        self.desire = log.Desire.none
