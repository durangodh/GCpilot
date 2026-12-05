"""s20/controls/long_tune.py and its hooks in master's long_mpc / longcontrol"""
import unittest
from types import SimpleNamespace as NS

import numpy as np

from s20.controls.long_tune import (BrakeComp, ClusterRatio, StartBoost, Tuning, hold_stop, obstacle_shift,
                                    COMFORT_BRAKE_MASTER, STOP_DISTANCE_MASTER)


def lead(d, v, present=True):
  return NS(present=present, dRel=d, vLeadK=v)


class TestLongTune(unittest.TestCase):
  def test_cluster_ratio_learns_steady_only(self):
    c = ClusterRatio(0.05)
    for _ in range(2000):
      r = c.update(27.78, 28.6, 0.0)  # real 100, cluster 103
    self.assertAlmostEqual(r, 27.78 / 28.6, places=3)
    before = r
    for _ in range(200):
      c.update(27.78, 25.0, 1.0)  # accelerating: not learnt
      c.update(3.0, 4.0, 0.0)     # too slow
    self.assertEqual(c.ratio, before)
    c2 = ClusterRatio(0.05)
    for _ in range(3000):
      c2.update(27.78, 20.0, 0.0)
    self.assertAlmostEqual(c2.ratio, ClusterRatio.HI, places=3)

  def test_obstacle_shift_identity_and_direction(self):
    v = np.array([0., 10., 20.])
    np.testing.assert_allclose(obstacle_shift(v, STOP_DISTANCE_MASTER, COMFORT_BRAKE_MASTER), 0., atol=1e-9)
    self.assertAlmostEqual(obstacle_shift(v, 4.0, COMFORT_BRAKE_MASTER)[0], 2.0)  # stops 2 m closer
    s = obstacle_shift(v, STOP_DISTANCE_MASTER, 3.0)  # harder braking allowed: closer at speed
    self.assertGreater(s[2], s[1])
    self.assertGreater(s[1], 0.)

  def test_tuning_reads_params(self):
    vals = {"S20StopDistance": 45, "S20ComfortBrake": 300}
    t = Tuning(get_int=vals.__getitem__)
    self.assertEqual(t.update(now=10.), (4.5, 3.0))

  def test_hold_stop(self):
    self.assertTrue(hold_stop(0.0, lead(6., 0.)))     # stopped behind a stopped lead
    self.assertFalse(hold_stop(0.0, lead(6., 1.5)))   # it pulls away
    self.assertTrue(hold_stop(0.0, lead(3.5, 1.5)))   # still too close
    self.assertFalse(hold_stop(0.0, lead(15., 0.)))   # far: creep up as the plan says
    self.assertTrue(hold_stop(0.8, lead(2.5, 0.)))    # crawling up to it
    self.assertFalse(hold_stop(5.0, lead(2.5, 0.)))
    self.assertFalse(hold_stop(0.0, lead(6., 0., present=False)))
    self.assertFalse(hold_stop(0.0, None))

  def test_brake_comp(self):
    b = BrakeComp(0.01, 0.5)
    for _ in range(300):
      c = b.update(-2.0, -1.5, 15., True)  # 0.5 short
    self.assertLess(c, -0.3)
    self.assertGreaterEqual(c, -BrakeComp.MAX)
    for _ in range(500):
      c = b.update(0.5, 0.5, 15., True)
    self.assertGreater(c, -0.01)
    b2 = BrakeComp(0.01, 0.5)
    for _ in range(300):
      c = b2.update(-2.0, -2.0, 15., True)  # brakes as asked
    self.assertAlmostEqual(c, 0., places=3)

  def test_start_boost(self):
    s = StartBoost(0.01)
    self.assertEqual(s.update(True, True, 0.0, 0.5, 0.3), 1.0)
    self.assertEqual(s.update(False, True, 0.2, 0.5, 0.3), 1.0)
    self.assertEqual(s.update(False, True, 0.6, 0.5, 0.3), 0.3)  # moving
    self.assertEqual(s.update(False, True, 0.0, 0.5, 0.3), 0.3)  # done until the next stop
    s.update(True, True, 0.0, 0.5, 0.3)
    outs = [s.update(False, True, 0.0, 0.5, 0.3) for _ in range(200)]
    self.assertEqual(outs[-1], 0.3)  # gives up after 1.5 s


class TestLongControlHooks(unittest.TestCase):
  def test_longcontrol_with_s20(self):
    import os
    os.environ["S20"] = "1"
    try:
      from opendbc.car.structs import CarParams
      from openpilot.selfdrive.controls.lib.longcontrol import LongControl, LongCtrlState
      CP = CarParams()
      CP.openpilotLongitudinalControl = True
      CP.longitudinalActuatorDelay = 0.5
      CP.stopAccel = -2.0
      CP.longitudinalTuning.kiBP = [0.]
      CP.longitudinalTuning.kiV = [0.]
      lc = LongControl(CP)
      self.assertIsNotNone(lc.s20_brake)
      CS = NS(brakePressed=False, cruiseState=NS(standstill=False), aEgo=0., vEgo=0.)
      lc.update(True, CS, -0.5, True, (-3.5, 2.0))
      self.assertEqual(lc.long_control_state, LongCtrlState.stopping)
      out = lc.update(True, CS, 0.4, False, (-3.5, 2.0))
      self.assertEqual(lc.long_control_state, LongCtrlState.pid)
      self.assertEqual(out, 1.0)
    finally:
      os.environ.pop("S20", None)


if __name__ == "__main__":
  unittest.main()
