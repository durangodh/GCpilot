"""opendbc_s20.patch, hyundai carcontroller MdpsRearm: 0 torque while the DH's MDPS re-arms after the >90 degree release"""
import unittest

from opendbc.car.hyundai.carcontroller import MdpsRearm


class TestMdpsRearm(unittest.TestCase):
  def run_seq(self, r, seq, start=0):
    """seq: (steer_req, mdps_active) per frame -> holds"""
    return [r.update(start + i, req, True, act) for i, (req, act) in enumerate(seq)]

  def test_rearms_from_zero_until_active(self):
    r = MdpsRearm()
    holds = self.run_seq(r, [(True, True)] * 5 + [(False, True)] + [(True, False)] * 10 + [(True, True)] * 3)
    self.assertEqual(holds[:6], [False] * 6)
    self.assertEqual(holds[6:8], [False, False])  # two frames off: waiting
    self.assertTrue(all(holds[8:16]))             # third frame off: 0 torque until active
    self.assertEqual(holds[16:], [False] * 3)

  def test_quick_recovery_no_hold(self):
    r = MdpsRearm()
    holds = self.run_seq(r, [(False, True), (True, False), (True, True)] + [(True, True)] * 10)
    self.assertFalse(any(holds))

  def test_hold_ends_after_one_second(self):
    r = MdpsRearm()
    holds = self.run_seq(r, [(False, True)] + [(True, False)] * 200)
    self.assertEqual(sum(holds), MdpsRearm.HOLD)

  def test_off_outside_release_window(self):
    r = MdpsRearm()
    holds = self.run_seq(r, [(False, True)] + [(True, True)] * 10 + [(True, False)] * 10)
    self.assertFalse(any(holds))

  def test_lat_inactive_resets(self):
    r = MdpsRearm()
    self.run_seq(r, [(False, True)] + [(True, False)] * 3)
    self.assertFalse(r.update(10, True, False, False))
    self.assertFalse(r.update(11, True, True, False))


if __name__ == "__main__":
  unittest.main()
