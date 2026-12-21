"""s20: the held B-CAN lamp of a NOO turn lasts the whole turn (NooTurnLamp)."""
from s20.glb.bcan_blinker_core import (NooTurnLamp, TURN_LAMP_OPPOSITE_BLOCK_S, TURN_LAMP_PAST_M,
                                       TURN_LAMP_PAST_MAX_M)

DT = 0.05


class Drive:
  def __init__(self):
    self.lamp = NooTurnLamp()
    self.t = 0.0
    self.lamp.update(self.t, 0, True, True, 0.0, 0.0, False, 0.0)

  def run(self, seconds, direction, v, angle, *, pressed=False, torque=0.0, keep=True, brake=False):
    out = None
    for _ in range(max(1, round(seconds / DT))):
      self.t += DT
      out = self.lamp.update(self.t, direction, keep, keep and not brake, v, angle, pressed, torque)
    return out


def test_lamp_stays_past_the_apex_and_ends_when_the_wheel_returns():
  d = Drive()
  assert d.run(4.0, 1, 8.0, 0.0) == 1            # approach, right turn
  assert d.run(1.0, 1, 4.0, -90.0) == 1          # entering
  assert d.run(2.0, 0, 4.0, -90.0) == 1          # the turn desire ended at the apex: the lamp stays
  assert d.lamp.reason == "turning"
  assert d.run(0.05, 0, 5.0, -15.0) == 0         # wheel back within 20 deg
  assert d.lamp.reason == "completed"


def test_the_same_turn_desire_does_not_light_it_again_but_the_next_turn_does():
  d = Drive()
  d.run(1.0, -1, 5.0, 0.0)
  d.run(2.0, -1, 4.0, 90.0)
  assert d.run(0.05, -1, 5.0, 5.0) == 0          # completed while the desire is still up
  assert d.run(2.0, -1, 5.0, 0.0) == 0
  assert d.run(0.5, 0, 5.0, 0.0) == 0
  assert d.run(0.05, -1, 5.0, 0.0) == -1         # a new turn


def test_a_stop_at_the_junction_keeps_it():
  d = Drive()
  d.run(2.0, -1, 6.0, 0.0)
  assert d.run(60.0, -1, 0.0, 0.0, brake=True) == -1   # red light
  assert d.run(60.0, 0, 0.0, 0.0, brake=True) == -1    # also when the desire drops while waiting
  assert d.run(2.0, 0, 3.0, 60.0) == -1
  assert d.run(0.05, 0, 3.0, 10.0) == 0


def test_a_brake_does_not_start_it():
  d = Drive()
  assert d.run(1.0, 1, 3.0, 0.0, brake=True) == 0
  assert d.run(0.05, 1, 3.0, 0.0) == 1


def test_a_wheel_turned_at_standstill_is_not_a_driven_turn():
  d = Drive()
  d.run(1.0, -1, 5.0, 0.0)
  assert d.run(10.0, -1, 0.0, 90.0) == -1        # turned while waiting
  assert d.run(0.5, -1, 2.0, 0.0) == -1          # straightened before moving: still waiting for the turn


def test_driving_past_without_turning_ends_it():
  d = Drive()
  d.run(0.05, 1, 10.0, 0.0)
  travel = 0.0
  while d.lamp.side:
    d.run(DT, 0, 10.0, 0.0)
    travel += 10.0 * DT
    assert travel < TURN_LAMP_PAST_MAX_M
  assert d.lamp.reason == "passed"
  assert TURN_LAMP_PAST_M <= d.lamp.end_travel < TURN_LAMP_PAST_M + 5.0


def test_a_wheel_off_centre_past_the_junction_ends_it_at_the_hard_limit():
  d = Drive()
  d.run(0.05, 1, 10.0, 0.0)
  while d.lamp.side:
    d.run(DT, 0, 10.0, -15.0)                    # never 30 deg: no entered turn, never centred
  assert d.lamp.reason == "passed"
  assert d.lamp.end_travel >= TURN_LAMP_PAST_MAX_M


def test_the_driver_steering_the_other_way_ends_it_and_blocks_a_new_start():
  d = Drive()
  d.run(1.0, 1, 5.0, 0.0)
  d.run(0.5, 1, 4.0, -40.0)
  assert d.run(0.05, 1, 4.0, 5.0, pressed=True, torque=1.5) == 0
  assert d.lamp.reason == "driver_opposite"
  assert d.run(0.05, -1, 4.0, 5.0) == 0          # blocked for a moment, any side
  assert d.run(TURN_LAMP_OPPOSITE_BLOCK_S, -1, 4.0, 0.0) == -1


def test_disengaging_ends_it_and_engaging_again_with_the_desire_up_lights_it():
  d = Drive()
  d.run(1.0, 1, 5.0, 0.0)
  assert d.run(0.05, 1, 5.0, 0.0, keep=False) == 0
  assert d.lamp.reason == "inputs"
  assert d.run(0.05, 1, 5.0, 0.0) == 1


def test_a_gap_in_the_inputs_ends_it():
  d = Drive()
  d.run(1.0, 1, 5.0, 0.0)
  d.t += 1.0
  assert d.run(0.05, 0, 5.0, 0.0) == 0
  assert d.lamp.reason == "inputs"
  d.run(0.5, 0, 5.0, 0.0)
  d.run(0.05, 1, 5.0, 0.0)
  assert d.lamp.update(d.t + DT, 1, True, True, float("nan"), 0.0, False, 0.0) == 0
