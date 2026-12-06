import unittest

from s20.controls.drive_mode import ECO, SAFE, NORM, FAST, DriveMode, clip_mode, next_mode, FOLLOW_RELEASE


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
    d.update(NORM, 0.05)
    self.assertEqual((d.t_follow(1.4), d.comfort_brake(2.5), d.accel(1.0), d.accel(-1.0)), (1.4, 2.5, 1.0, -1.0))
    d.update(SAFE, 0.05)
    self.assertAlmostEqual(d.t_follow(1.4), 1.4 * 1.2)          # longer: at once
    self.assertAlmostEqual(d.comfort_brake(2.5), 2.25)
    self.assertAlmostEqual(d.accel(1.0), 0.8)
    self.assertEqual(d.accel(-2.0), -2.0)                       # braking never scaled
    d.update(NORM, 0.05)
    self.assertAlmostEqual(d.follow, 1.2 - FOLLOW_RELEASE * 0.05)  # shorter: eased in
    for _ in range(200):
      d.update(NORM, 0.05)
    self.assertEqual(d.follow, 1.0)
    d.update(ECO, 0.05)
    self.assertAlmostEqual(d.t_follow(1.0), 1.1)
    self.assertAlmostEqual(d.accel(1.0), 0.9)
    d.update(FAST, 0.05)
    self.assertAlmostEqual(d.accel(1.0), 1.2)
    self.assertEqual(d.accel(1.0, lead_plan=True), 1.0)         # FAST: the lead's plan as it is
    d.update(SAFE, 0.05)
    self.assertAlmostEqual(d.accel(1.0, lead_plan=True), 0.8)   # softer modes: the lead's plan too


if __name__ == "__main__":
  unittest.main()
