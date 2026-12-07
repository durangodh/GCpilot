import json, os, tempfile, time, unittest

from s20.navi import params_extra, planner_hook, speed


def guide(sdi):
  return {"stream_updated_at_ms": {"speed": time.time() * 1000}, "speed": {"road_limit_kph": 60, "sdi": sdi}}


class TestPlannerHook(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    planner_hook.CTRL_FILE = os.path.join(self.tmp.name, "ctrl.json")
    self.guide_file = os.path.join(self.tmp.name, "guide.json")
    self.values = params_extra.values
    params_extra.values = lambda d=None: dict(params_extra.DEFAULTS)

  def tearDown(self):
    params_extra.values = self.values
    self.tmp.cleanup()

  def hook(self, sdi):
    with open(self.guide_file, "w") as f:
      json.dump(guide(sdi), f)
    h = planner_hook.NaviPlannerHook()
    h.guide = speed.GuideReader(self.guide_file)
    return h

  def test_bump_slows_and_widens_decel(self):
    h = self.hook({"type": 22, "distance_m": 60})
    v, a_min = h.apply(80 / 3.6, 60 / 3.6, True, -0.5)
    self.assertLess(v, 60 / 3.6)
    self.assertLessEqual(a_min, -1.0)
    info = json.load(open(planner_hook.CTRL_FILE))
    self.assertTrue(info["active"])
    self.assertEqual(info["apply_source"], "bump")

  def test_camera_far_does_not_cap(self):
    h = self.hook({"type": 1, "distance_m": 3000, "speed_limit_kph": 60})
    v, a_min = h.apply(70 / 3.6, 70 / 3.6, True, -0.5)
    self.assertAlmostEqual(v, 70 / 3.6)
    self.assertEqual(a_min, -0.5)

  def test_camera_near_caps(self):
    h = self.hook({"type": 1, "distance_m": 150, "speed_limit_kph": 50})
    v, _ = h.apply(90 / 3.6, 80 / 3.6, True, -0.5)
    self.assertLess(v, 80 / 3.6)

  def test_stock_scc_left_alone(self):
    h = self.hook({"type": 22, "distance_m": 60})
    v, a_min = h.apply(80 / 3.6, 60 / 3.6, False, -0.5)
    self.assertAlmostEqual(v, 80 / 3.6)
    self.assertEqual(a_min, -0.5)
    self.assertFalse(json.load(open(planner_hook.CTRL_FILE))["active"])


if __name__ == "__main__":
  unittest.main()
