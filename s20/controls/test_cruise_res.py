# GC pilot: RES with cruise off as the reference (CruiseHelper): the set speed before the brake / cancel as it is, the
# speed now when there was none since cruise main on
import unittest
from collections import deque

from cereal import car
from opendbc.car.hyundai.carstate import BUTTONS_DICT
from openpilot.selfdrive.controls.neokii.cruise_state_manager import CruiseStateManager

RES, SET, CANCEL = 1, 2, 4  # the wheel's raw values (BUTTONS_DICT)


class TestCruiseRes(unittest.TestCase):
  def setUp(self):
    self.m = CruiseStateManager()
    self.m.resume = self.m.auto = self.m.remote = None
    self.m.is_metric = True

  def step(self, kph, wheel=0, brake=False, frames=1, available=True):
    for _ in range(frames):
      cs = car.CarState.new_message()
      cs.vEgoCluster = kph / 3.6
      cs.brakePressed = brake
      self.m.update(cs, deque([0]), deque([wheel]), BUTTONS_DICT, available=available)

  def press(self, kph, wheel):
    self.step(kph, wheel, frames=3)
    self.step(kph, frames=2)

  def set_kph(self):
    return round(self.m.speed * 3.6)

  def test_res_after_brake_is_the_set_speed_before(self):
    for now in (40, 90):  # below and above the earlier set speed: it comes back as it was
      self.setUp()
      self.press(70, SET)
      self.assertEqual((self.m.enabled, self.set_kph()), (True, 70))
      self.step(70, brake=True)
      self.step(now)
      self.assertFalse(self.m.enabled)
      self.press(now, RES)
      self.assertEqual((self.m.enabled, self.set_kph()), (True, 70))

  def test_res_after_cancel_is_the_set_speed_before(self):
    self.press(60, SET)
    self.press(60, CANCEL)
    self.assertFalse(self.m.enabled)
    self.press(85, RES)
    self.assertEqual(self.set_kph(), 60)

  def test_res_first_is_the_speed_now(self):
    self.press(52, RES)
    self.assertEqual((self.m.enabled, self.set_kph()), (True, 52))

  def test_res_after_cruise_main_off_on_is_the_speed_now(self):
    self.press(70, SET)
    self.step(70, available=False)
    self.step(45, available=True)
    self.press(45, RES)
    self.assertEqual(self.set_kph(), 45)


if __name__ == "__main__":
  unittest.main()
