import unittest
from types import SimpleNamespace

from s20.controls.cruise_auto import CruiseAuto

DEFAULTS = {"AutoSpeedUptoRoadSpeedLimit": 100, "AutoRoadSpeedLimitOffset": -1, "AutoRoadSpeedAdjust": 50,
            "AutoNaviSpeedSafetyFactor": 105}


def cs(kph=60., brake=False, gas=False):
  return SimpleNamespace(vEgo=kph / 3.6, brakePressed=brake, gasPressed=gas)


class Road:
  def __init__(self, kph):
    self.kph = kph

  def __call__(self):
    return self.kph


class TestCruiseAuto(unittest.TestCase):
  def make(self, limit=80., **cfg):
    road = Road(limit)
    return CruiseAuto(dict(DEFAULTS, **cfg), road_limit=road), road

  def test_speeds_up_behind_a_lead_to_the_limit(self):
    a, _ = self.make()
    set_kph, out = 60., []
    for t in range(6):
      v = a.update(cs(60), True, set_kph, 30., 80., float(t))  # lead + 5 over the set speed
      if v is not None:
        set_kph = v
      out.append(set_kph)
    self.assertEqual(out, [65., 70., 75., 80., 80., 80.])

  def test_percent_of_the_limit(self):
    a, _ = self.make(AutoSpeedUptoRoadSpeedLimit=110)  # 88 km/h
    self.assertEqual(a.update(cs(80), True, 85., 30., 85., 0.), 88.)

  def test_needs_a_close_lead_going_near_the_set_speed(self):
    a, _ = self.make()
    self.assertIsNone(a.update(cs(60), True, 60., 0., 0., 0.))     # no lead
    self.assertIsNone(a.update(cs(60), True, 60., 70., 60., 1.))   # 70 m: too far
    self.assertIsNone(a.update(cs(60), True, 60., 30., 55., 2.))   # 55 + 5 not over 60
    self.assertEqual(a.update(cs(60), True, 60., 30., 56., 3.), 65.)

  def test_brake_pauses_until_gas_or_stop(self):
    a, _ = self.make()
    a.update(cs(60, brake=True), True, 60., 30., 60., 0.)
    self.assertIsNone(a.update(cs(60), True, 60., 30., 60., 1.))
    self.assertEqual(a.update(cs(60, gas=True), True, 60., 30., 60., 2.), 65.)
    a.update(cs(60, brake=True), True, 60., 30., 60., 3.)
    self.assertIsNone(a.update(cs(60), True, 60., 30., 60., 4.))
    self.assertEqual(a.update(cs(0), True, 60., 30., 60., 5.), 65.)

  def test_lower_limit_adjust_halfway(self):
    a, road = self.make()
    a.update(cs(80), True, 80., 0., 0., 0.)
    road.kph = 60.
    self.assertEqual(a.update(cs(80), True, 80., 0., 0., 1.), 70.)  # 60 x 0.5 + 80 x 0.5
    self.assertIsNone(a.update(cs(80), True, 70., 0., 0., 2.))       # once per change
    road.kph = 100.
    self.assertIsNone(a.update(cs(80), True, 70., 0., 0., 3.))       # higher: kept

  def test_adjust_0_keeps(self):
    a, road = self.make(AutoRoadSpeedAdjust=0)
    a.update(cs(80), True, 80., 0., 0., 0.)
    road.kph = 60.
    self.assertIsNone(a.update(cs(80), True, 80., 0., 0., 1.))

  def test_adjust_minus_1_jumps_to_the_new_limit(self):
    a, road = self.make(AutoRoadSpeedAdjust=-1)
    a.update(cs(80), True, 80., 0., 0., 0.)
    road.kph = 60.
    self.assertAlmostEqual(a.update(cs(80), True, 80., 0., 0., 1.), 63.)  # x 105 %
    a, road = self.make(AutoRoadSpeedAdjust=-1, AutoRoadSpeedLimitOffset=10)
    a.update(cs(80), True, 80., 0., 0., 0.)
    road.kph = 100.
    self.assertEqual(a.update(cs(80), True, 80., 0., 0., 1.), 110.)

  def test_off_and_no_limit(self):
    a, _ = self.make(AutoSpeedUptoRoadSpeedLimit=0)
    self.assertIsNone(a.update(cs(60), True, 60., 30., 60., 0.))
    a, _ = self.make(limit=0.)
    self.assertIsNone(a.update(cs(60), True, 60., 30., 60., 0.))

  def test_cruise_off_changes_nothing(self):
    a, _ = self.make()
    self.assertIsNone(a.update(cs(60), False, 60., 30., 60., 0.))

  def test_res_speed(self):
    a, _ = self.make(AutoRoadSpeedLimitOffset=10)
    self.assertIsNone(a.res_speed())  # no limit read yet
    a.update(cs(60), False, 60., 0., 0., 0.)
    self.assertEqual(a.res_speed(), 90.)
    a, _ = self.make()
    a.update(cs(60), False, 60., 0., 0., 0.)
    self.assertIsNone(a.res_speed())  # offset -1: off
    a, _ = self.make(AutoSpeedUptoRoadSpeedLimit=0, AutoRoadSpeedLimitOffset=10)
    a.update(cs(60), False, 60., 0., 0., 0.)
    self.assertIsNone(a.res_speed())


if __name__ == "__main__":
  unittest.main()


def test_road_adjust_to_the_reference_once():
  import os
  import tempfile
  from s20.navi import params_extra as pe
  assert pe.DEFAULTS["AutoRoadSpeedAdjust"] == 0
  for before, after in ((50, 0), (30, 30), (-1, -1)):
    d = tempfile.mkdtemp()
    with open(os.path.join(d, "AutoRoadSpeedAdjust"), "w") as f:
      f.write(str(before))
    pe.migrate_road_adjust_ref(d)
    assert pe.get_int("AutoRoadSpeedAdjust", d) == after
  pe.put_int("AutoRoadSpeedAdjust", 50, d)  # the driver chooses 50 afterwards: kept
  pe.migrate_road_adjust_ref(d)
  assert pe.get_int("AutoRoadSpeedAdjust", d) == 50
