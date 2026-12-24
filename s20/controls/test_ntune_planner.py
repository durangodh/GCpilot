# GC pilot: NTUNE accel / brake (scc_v3.json) drives the planner live: start early (the planner's action time),
# brake strength (comfortBrake) and stop distance (the reference's 0.2 s since 2026-12-19, 2.4 since
# 2026-12-18; 5.0 m since 2026-12-24); earlier defaults move over once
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
    self.assertAlmostEqual(ntune.ntune_stop_distance(), 5.0)
    self.assertEqual(self.read()["plannerDefaults"], 6)

  def test_rom_values_kept(self):
    self.write({"longActuatorDelay": 0.5, "comfortBrake": 2.8, "stopDistance": 5.0})
    self.assertAlmostEqual(ntune.ntune_long_delay(), 0.2)  # the phone ROM's default: moves to the reference's
    self.assertAlmostEqual(ntune.ntune_comfort_brake(), 2.8)  # changed by the user: kept
    self.assertAlmostEqual(ntune.ntune_stop_distance(), 5.0)
    self.assertEqual(self.read()["plannerDefaults"], 6)

  def test_v3_rom_defaults_move_to_the_reference_once(self):
    self.write({"plannerDefaults": 3, "longActuatorDelay": 0.5, "comfortBrake": 2.6, "stopDistance": 5.0})
    self.assertAlmostEqual(ntune.ntune_comfort_brake(), 2.4)
    self.assertAlmostEqual(ntune.ntune_stop_distance(), 5.0)
    conf = self.read()
    conf["stopDistance"] = 5.5  # chosen again afterwards: stays
    self.write(conf)
    ntune.ntunes[ntune.GroupType.SCC].handle()
    self.assertAlmostEqual(ntune.ntune_stop_distance(), 5.5)

  def test_v3_custom_values_kept(self):
    self.write({"plannerDefaults": 3, "longActuatorDelay": 0.5, "comfortBrake": 2.7, "stopDistance": 6.0})
    self.assertAlmostEqual(ntune.ntune_comfort_brake(), 2.7)
    self.assertAlmostEqual(ntune.ntune_stop_distance(), 6.0)

  def test_v4_action_time_moves_to_the_reference_once(self):
    self.write({"plannerDefaults": 4, "longActuatorDelay": 0.5, "comfortBrake": 2.6, "stopDistance": 5.0})
    self.assertAlmostEqual(ntune.ntune_long_delay(), 0.2)
    self.assertAlmostEqual(ntune.ntune_comfort_brake(), 2.6)  # v4 values: kept
    conf = self.read()
    conf["longActuatorDelay"] = 0.5  # chosen again afterwards: stays
    self.write(conf)
    ntune.ntunes[ntune.GroupType.SCC].handle()
    self.assertAlmostEqual(ntune.ntune_long_delay(), 0.5)

  def test_v5_stop_distance_moves_once_and_a_chosen_one_stays(self):
    self.write({"plannerDefaults": 5, "longActuatorDelay": 0.2, "comfortBrake": 2.4, "stopDistance": 5.5})
    self.assertAlmostEqual(ntune.ntune_stop_distance(), 5.0)
    self.write({"plannerDefaults": 5, "longActuatorDelay": 0.2, "comfortBrake": 2.4, "stopDistance": 4.5})
    ntune.ntunes[ntune.GroupType.SCC].handle()
    self.assertAlmostEqual(ntune.ntune_stop_distance(), 4.5)

  def test_v2_action_time_ends_at_the_reference(self):
    self.write({"plannerDefaults": 2, "longActuatorDelay": 0.2, "comfortBrake": 2.6, "stopDistance": 5.0})
    self.assertAlmostEqual(ntune.ntune_long_delay(), 0.2)

  def test_v1_defaults_move_to_the_rom_values_once(self):
    self.write({"plannerDefaults": 1, "longActuatorDelay": 0.5, "comfortBrake": 2.4, "stopDistance": 5.5})
    self.assertAlmostEqual(ntune.ntune_long_delay(), 0.2)  # the phone ROM's 0.5: moves to the reference's
    self.assertAlmostEqual(ntune.ntune_comfort_brake(), 2.4)
    self.assertAlmostEqual(ntune.ntune_stop_distance(), 5.0)
    self.assertEqual(self.read()["plannerDefaults"], 6)
    conf = self.read()
    conf["stopDistance"] = 5.5  # chosen again afterwards: stays
    self.write(conf)
    ntune.ntunes[ntune.GroupType.SCC].handle()
    self.assertAlmostEqual(ntune.ntune_stop_distance(), 5.5)

  def test_v1_custom_values_kept(self):
    self.write({"plannerDefaults": 1, "longActuatorDelay": 0.3, "comfortBrake": 2.7, "stopDistance": 6.0})
    self.assertAlmostEqual(ntune.ntune_long_delay(), 0.3)
    self.assertAlmostEqual(ntune.ntune_comfort_brake(), 2.7)
    self.assertAlmostEqual(ntune.ntune_stop_distance(), 6.0)

  def test_live_change(self):
    self.write({"plannerDefaults": 4, "longActuatorDelay": 0.5, "comfortBrake": 2.6, "stopDistance": 5.0})
    self.assertAlmostEqual(ntune.ntune_stop_distance(), 5.0)
    self.write({"plannerDefaults": 4, "longActuatorDelay": 0.35, "comfortBrake": 2.7, "stopDistance": 6.5})
    ntune.ntunes[ntune.GroupType.SCC].handle()  # what the directory's change signal runs
    self.assertAlmostEqual(ntune.ntune_long_delay(), 0.35)
    self.assertAlmostEqual(ntune.ntune_comfort_brake(), 2.7)
    self.assertAlmostEqual(ntune.ntune_stop_distance(), 6.5)

  def test_out_of_range_clipped(self):
    self.write({"plannerDefaults": 1, "longActuatorDelay": 3.0, "comfortBrake": 1.0, "stopDistance": 9.0})
    self.assertAlmostEqual(ntune.ntune_long_delay(), 1.0)
    self.assertAlmostEqual(ntune.ntune_comfort_brake(), 2.3)  # the phone ROM's lowest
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
