"""the top accel by speed from nTune (CruiseMaxVals0..5), the phone ROM's Hyundai gas limits by default"""
import pytest

from opendbc.car.hyundai.interface import CarInterface
from openpilot.selfdrive.controls.lib import accel_limits as al


class FakeParams:
  def __init__(self, values=None):
    self.values = values or {}

  def get(self, key, return_default=False):
    return self.values.get(key)


@pytest.mark.parametrize("kph", [0, 5, 10, 20, 30, 50, 70, 100, 130, 140, 150, 180])
def test_defaults_are_the_phone_roms(kph):
  rom = CarInterface.get_pid_accel_limits(None, kph / 3.6, 0.)[1]
  assert al.CruiseMaxAccel(FakeParams()).update(kph / 3.6) == pytest.approx(rom)


def test_ntune_values_and_bad_ones():
  p = FakeParams({"CruiseMaxVals0": 120, "CruiseMaxVals2": 250, "CruiseMaxVals3": "x"})
  vals = al.read_cruise_max(p)
  assert vals[0] == pytest.approx(1.2)
  assert vals[2] == pytest.approx(al.CRUISE_MAX_DEFAULTS[2])  # above 2.0
  assert vals[3] == pytest.approx(al.CRUISE_MAX_DEFAULTS[3])


def test_read_once_a_second():
  p = FakeParams()
  c = al.CruiseMaxAccel(p)
  p.values["CruiseMaxVals0"] = 100
  for _ in range(al.READ_FRAMES - 1):
    assert c.update(0.) == pytest.approx(1.8)
  assert c.update(0.) == pytest.approx(1.0)


@pytest.mark.parametrize("gap, rom", [(1, 1.0), (2, 1.2), (3, 1.5), (4, 1.8)])
def test_t_follow_from_ntune(gap, rom):
  from openpilot.selfdrive.controls.lib.longitudinal_planner_np import read_t_follow
  assert read_t_follow(FakeParams(), gap) == pytest.approx(rom)  # missing: the phone ROM's
  assert read_t_follow(FakeParams({f"TFollowGap{gap}": 135}), gap) == pytest.approx(1.35)
  assert read_t_follow(FakeParams({f"TFollowGap{gap}": 900}), gap) == pytest.approx(rom)  # out of range
