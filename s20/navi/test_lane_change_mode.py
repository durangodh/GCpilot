import os
import tempfile
import unittest

from s20.navi import params_extra as pe


class TestLaneChangeMode(unittest.TestCase):
  def run_with(self, **vals):
    d = tempfile.mkdtemp()
    for k, v in vals.items():
      with open(os.path.join(d, k), "w") as f:
        f.write(str(v))
    pe.migrate_lane_change_mode(d)
    return pe.get_int("AutoLaneChangeEnabled", d), pe.get_int("AutoLaneChangeTimer", d), d

  def test_timer_alone_was_auto(self):
    self.assertEqual(self.run_with(AutoLaneChangeEnabled=0, AutoLaneChangeTimer=5, S20LaneChangeMode=0)[:2], (1, 5))

  def test_auto_without_timer_started_at_one_second(self):
    self.assertEqual(self.run_with(AutoLaneChangeEnabled=1, AutoLaneChangeTimer=0)[:2], (1, 3))

  def test_nudge_stays_nudge(self):
    self.assertEqual(self.run_with(AutoLaneChangeEnabled=0, AutoLaneChangeTimer=0)[:2], (0, 3))

  def test_once(self):
    _, _, d = self.run_with(AutoLaneChangeEnabled=0, AutoLaneChangeTimer=0)
    with open(os.path.join(d, "AutoLaneChangeTimer"), "w") as f:
      f.write("2")  # nudge chosen with a wait kept from auto
    pe.migrate_lane_change_mode(d)
    self.assertEqual(pe.get_int("AutoLaneChangeEnabled", d), 0)


if __name__ == "__main__":
  unittest.main()
