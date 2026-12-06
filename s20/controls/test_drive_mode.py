import unittest

from s20.controls.drive_mode import (ECO, SAFE, NORM, FAST, AutoSafe, DriveMode, clip_mode, next_mode, ACCEL_RATE, BRAKE_RATE,
                                     FOLLOW_RAISE, FOLLOW_RELEASE)

DT = 0.01


class TestDriveMode(unittest.TestCase):
  def test_steps(self):
    self.assertEqual([next_mode(m) for m in (ECO, SAFE, NORM, FAST)], [SAFE, NORM, FAST, ECO])
    self.assertEqual([clip_mode(m) for m in (0, 5, "x", None, 2)], [NORM, NORM, NORM, NORM, SAFE])

  def test_card_first_then_the_setting(self):
    store = {"S20DriveMode": ECO}
    d = DriveMode(get_int=store.get)
    self.assertEqual(d.update(FAST, 0.05, now=0.), FAST)        # card's mode
    self.assertEqual(d.update(0, 0.05, now=10.), ECO)           # no card: the setting
    store["S20DriveMode"] = SAFE
    self.assertEqual(d.update(0, 0.05, now=10.5), ECO)          # read once a second
    self.assertEqual(d.update(0, 0.05, now=11.1), SAFE)
    store["S20DriveMode"] = 9
    self.assertEqual(d.update(0, 0.05, now=12.2), NORM)         # out of range: NORM

  def test_follow_brake_accel(self):
    d = DriveMode(get_int=lambda k: NORM)
    def settle(mode, seconds=5.):
      for _ in range(round(seconds / 0.05)):
        d.update(mode, 0.05)
    d.update(NORM, 0.05)
    self.assertEqual((d.t_follow(1.4), d.comfort_brake(2.5), d.accel(1.0), d.accel(-1.0)), (1.4, 2.5, 1.0, -1.0))
    d.update(SAFE, 0.05)                                         # eased in, no step
    self.assertAlmostEqual(d.follow, 1.0 + FOLLOW_RAISE * 0.05)
    self.assertAlmostEqual(d.brake_f, 1.0 - BRAKE_RATE * 0.05)
    self.assertAlmostEqual(d.accel_f, 1.0 - ACCEL_RATE * 0.05)
    settle(SAFE, 1.)
    self.assertAlmostEqual(d.accel(1.0), 0.8)                    # 0.5 s
    self.assertLess(d.follow, 1.2)
    settle(SAFE, 1.1)
    self.assertAlmostEqual(d.t_follow(1.4), 1.4 * 1.2)           # 2 s
    self.assertAlmostEqual(d.comfort_brake(2.5), 2.25)
    self.assertEqual(d.accel(-2.0), -2.0)                        # braking never scaled
    d.update(NORM, 0.05)
    self.assertAlmostEqual(d.follow, 1.2 - FOLLOW_RELEASE * 0.05)  # shorter: slower still
    settle(NORM)
    self.assertEqual((d.follow, d.accel_f, d.brake_f), (1.0, 1.0, 1.0))
    settle(ECO)
    self.assertAlmostEqual(d.t_follow(1.0), 1.1)
    self.assertAlmostEqual(d.accel(1.0), 0.9)
    settle(FAST)
    self.assertAlmostEqual(d.accel(1.0), 1.2)
    self.assertEqual(d.accel(1.0, lead_plan=True), 1.0)          # FAST: the lead's plan as it is
    settle(SAFE)
    self.assertAlmostEqual(d.accel(1.0, lead_plan=True), 0.8)    # softer modes: the lead's plan too


class TestAutoSafe(unittest.TestCase):
  def run_for(self, a, seconds, v_ego, lead):
    out = None
    for _ in range(round(seconds / DT)):
      out = a.update(v_ego, lead, DT)
    return out

  def test_stopped_lead_enters_quickly(self):
    a = AutoSafe()
    self.assertFalse(self.run_for(a, 0.2, 10., (30., 0., 0., 1)))
    self.assertTrue(self.run_for(a, 0.15, 10., (30., 0., 0., 1)))
    self.assertFalse(AutoSafe().update(10., (60., 0., 0., 1), DT))    # far away: not yet

  def test_slow_traffic_enters_after_8s(self):
    a = AutoSafe()
    self.assertFalse(self.run_for(a, 7.5, 20 / 3.6, (15., 6., 0., 1)))
    self.assertTrue(self.run_for(a, 0.6, 20 / 3.6, (15., 6., 0., 1)))
    b = AutoSafe()
    self.assertFalse(self.run_for(b, 20., 50 / 3.6, (25., 14., 0., 1)))  # flowing: never

  def test_leaves_when_the_lead_pulls_away_or_traffic_flows(self):
    a = AutoSafe()
    self.run_for(a, 1., 0., (8., 0., 0., 1))
    self.assertTrue(a.safe)
    self.assertTrue(self.run_for(a, 0.3, 0.5, (9., 2., 1.5, 1)))      # short pull: stays
    self.assertTrue(self.run_for(a, 0.2, 1., (10., 3., 0.5, 1)))
    self.assertFalse(self.run_for(a, 0.6, 1., (10., 3., 1.5, 1)))     # 0.5 s of > 1 m/s^2: back
    a = AutoSafe()
    self.run_for(a, 1., 0., (8., 0., 0., 1))
    self.assertTrue(self.run_for(a, 2.5, 45 / 3.6, (30., 45 / 3.6, 0., 1)))
    self.assertFalse(self.run_for(a, 0.6, 45 / 3.6, (30., 45 / 3.6, 0., 1)))  # 3 s flowing

  def test_new_lead_restarts_and_clear_road(self):
    a = AutoSafe()
    self.run_for(a, 1., 0., (8., 0., 0., 1))
    self.run_for(a, 0.4, 1., (10., 3., 1.5, 1))
    self.assertTrue(self.run_for(a, 0.3, 1., (10., 3., 1.5, 2)))      # another lead: its own 0.5 s
    self.assertTrue(self.run_for(a, 3., 20 / 3.6, None))              # no lead: 4 s at 15 km/h or more
    self.assertTrue(self.run_for(a, 3., 10 / 3.6, None))              # too slow: the clock stays at 0
    self.assertFalse(self.run_for(a, 4.1, 20 / 3.6, None))
    self.assertFalse(AutoSafe().update(10., (float("nan"), 0., 0., 1), DT))


if __name__ == "__main__":
  unittest.main()
