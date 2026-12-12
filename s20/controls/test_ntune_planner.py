# GC pilot: NTUNE accel / brake (scc_v3.json) drives the planner live: start early (the planner's action time),
# brake strength (comfortBrake) and stop distance; the old defaults move over to the planner's once
import json
import tempfile
import unittest
from unittest import mock

from openpilot.selfdrive.controls import ntune


class TestNtunePlanner(unittest.TestCase):
  def setUp(self):
    self.dir = tempfile.mkdtemp() + "/"
    self.patches = [mock.patch.object(ntune, "CONF_PATH", self.dir), mock.patch.dict(ntune.ntunes, {}, clear=True)]
    for p in self.patches:
      p.start()

  def tearDown(self):
    for p in self.patches:
      p.stop()

  def write(self, conf):
    with open(self.dir + "scc_v3.json", "w") as f:
      json.dump(conf, f)

  def read(self):
    with open(self.dir + "scc_v3.json") as f:
      return json.load(f)

  def test_fresh_defaults(self):
    self.assertAlmostEqual(ntune.ntune_long_delay(), 0.2)
    self.assertAlmostEqual(ntune.ntune_comfort_brake(), 2.4)
    self.assertAlmostEqual(ntune.ntune_stop_distance(), 5.5)
    self.assertEqual(self.read()["plannerDefaults"], 1)

  def test_old_defaults_move_over_once_custom_kept(self):
    self.write({"longActuatorDelay": 0.5, "comfortBrake": 2.8, "stopDistance": 5.0})
    self.assertAlmostEqual(ntune.ntune_long_delay(), 0.2)
    self.assertAlmostEqual(ntune.ntune_comfort_brake(), 2.8)  # changed by the user: kept
    self.assertAlmostEqual(ntune.ntune_stop_distance(), 5.5)
    # once: 0.5 chosen again afterwards stays
    conf = self.read()
    conf["longActuatorDelay"] = 0.5
    self.write(conf)
    ntune.ntunes[ntune.GroupType.SCC].handle()
    self.assertAlmostEqual(ntune.ntune_long_delay(), 0.5)

  def test_live_change(self):
    self.write({"plannerDefaults": 1, "longActuatorDelay": 0.2, "comfortBrake": 2.4, "stopDistance": 5.5})
    self.assertAlmostEqual(ntune.ntune_stop_distance(), 5.5)
    self.write({"plannerDefaults": 1, "longActuatorDelay": 0.35, "comfortBrake": 2.7, "stopDistance": 6.5})
    ntune.ntunes[ntune.GroupType.SCC].handle()  # what the directory's change signal runs
    self.assertAlmostEqual(ntune.ntune_long_delay(), 0.35)
    self.assertAlmostEqual(ntune.ntune_comfort_brake(), 2.7)
    self.assertAlmostEqual(ntune.ntune_stop_distance(), 6.5)

  def test_out_of_range_clipped(self):
    self.write({"plannerDefaults": 1, "longActuatorDelay": 3.0, "comfortBrake": 1.0, "stopDistance": 9.0})
    self.assertAlmostEqual(ntune.ntune_long_delay(), 1.0)
    self.assertAlmostEqual(ntune.ntune_comfort_brake(), 2.0)
    self.assertAlmostEqual(ntune.ntune_stop_distance(), 7.0)

  def test_planner_reads_them(self):
    from openpilot.selfdrive.carrot import carrot_functions as cf
    self.write({"plannerDefaults": 1, "longActuatorDelay": 0.2, "comfortBrake": 2.7, "stopDistance": 6.0})
    planner = cf.CarrotPlanner()
    planner._params_update()
    self.assertAlmostEqual(planner.comfortBrake, 2.7)
    self.assertAlmostEqual(planner.stop_distance, 6.0)
    for _ in range(120):  # the params cycle no longer overwrites the stop distance
      planner._params_update()
    self.assertAlmostEqual(planner.stop_distance, 6.0)


if __name__ == "__main__":
  unittest.main()
