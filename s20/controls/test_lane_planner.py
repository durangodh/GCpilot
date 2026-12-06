"""s20/controls/lane_planner.py: lane line mode (S20LaneLines), the lane centre path, the lateral MPC on it in plannerd
and the lag-adjusted curvature controlsd steers by. The model's frame: x forward, y right; curvature + = right."""
import unittest

import numpy as np

from openpilot.cereal import log
from openpilot.selfdrive.controls.lib.drive_helpers import CONTROL_N
from openpilot.selfdrive.modeld.constants import ModelConstants

from s20.controls.lane_planner import LanePath, Settings, lag_adjusted_curvature

LCS = log.LaneChangeState
V = 20.0
T = np.array(ModelConstants.T_IDXS)
X = np.array(ModelConstants.X_IDXS)


def model(left=-2.35, right=1.35, probs=(0.9, 0.9), stds=(0.1, 0.1), path_y=0.0, v=V, state=LCS.off, k=0.0):
  """k: the model's path curves at this curvature (y = k x^2 / 2, heading k x, yaw rate k v)"""
  md = log.ModelDataV2.new_message()
  md.position.t, md.position.x = T.tolist(), (v * T).tolist()
  md.position.y, md.position.z = (path_y + k * (v * T) ** 2 / 2).tolist(), [0.] * len(T)
  for f in (md.orientation, md.orientationRate):
    f.t, f.x, f.y, f.z = T.tolist(), [0.] * len(T), [0.] * len(T), [0.] * len(T)
  md.orientation.z = (k * v * T).tolist()
  md.orientationRate.z = [k * v] * len(T)
  md.velocity.t, md.velocity.x = T.tolist(), [v] * len(T)
  md.velocity.y, md.velocity.z = [0.] * len(T), [0.] * len(T)
  lines = md.init("laneLines", 4)
  for i, y in enumerate((left - 3.7, left, right, right + 3.7)):
    lines[i].t, lines[i].x = (X / v).tolist(), X.tolist()
    lines[i].y, lines[i].z = [y] * len(X), [0.] * len(X)
  md.laneLineProbs = [0.5, probs[0], probs[1], 0.5]
  md.laneLineStds = [0.5, stds[0], stds[1], 0.5]
  md.meta.laneChangeState = state
  return md


def path(lp, md, offset=0.0):
  lp.parse_model(md)
  xyz = np.column_stack([md.position.x, md.position.y, md.position.z])
  return lp.get_d_path(V, T, xyz, offset)[:, 1]


class TestLanePath(unittest.TestCase):
  def test_centre_of_two_lines(self):
    y = path(LanePath(), model())  # the car 0.5 m right of the centre
    self.assertTrue(np.allclose(y, -0.5, atol=1e-3))

  def test_unsure_lines_keep_the_model_path(self):
    lp = LanePath()
    y = path(lp, model(probs=(0.05, 0.05), path_y=0.3))
    self.assertLess(lp.d_prob, 0.15)
    self.assertTrue(np.all(np.abs(y - 0.3) < np.abs(y + 0.5)))   # nearer the model's path
    y = path(lp, model(stds=(0.4, 0.4), path_y=0.3))             # sure but blurry lines: not used
    self.assertTrue(np.allclose(y, 0.3, atol=1e-3))

  def test_too_wide_lane_ignored(self):
    lp = LanePath()
    path(lp, model(left=-3.0, right=2.6, path_y=0.2))  # 5.6 m: a merge or an exit
    self.assertEqual(lp.d_prob, 0.0)

  def test_one_line_and_the_learned_width(self):
    lp = LanePath()
    for _ in range(25):  # one reading
      path(lp, model(left=-1.75, right=1.75))
    self.assertAlmostEqual(lp.lane_width, 3.5)
    y = path(lp, model(left=-2.0, right=1.5, probs=(0.9, 0.0)))  # only the left line: half the width from it
    self.assertTrue(np.allclose(y, -2.0 + 1.75, atol=1e-3))

  def test_lane_change_fades_the_lines(self):
    lp = LanePath()
    for _ in range(10):
      path(lp, model(path_y=1.0, state=LCS.laneChangeStarting))
    self.assertAlmostEqual(lp.d_prob, 0.0)  # 2 / s down: gone after 0.5 s
    y = path(lp, model(path_y=1.0, state=LCS.laneChangeStarting))
    self.assertTrue(np.allclose(y, 1.0))
    path(lp, model(path_y=1.0, state=LCS.laneChangeFinishing))
    self.assertGreater(lp.d_prob, 0.0)
    path(lp, model())
    self.assertEqual(lp.lane_change_ll_prob, 1.0)

  def test_offset(self):
    self.assertTrue(np.allclose(path(LanePath(), model(), offset=0.1), -0.6, atol=1e-3))  # 10 cm left (y + = right)


class TestLagAdjusted(unittest.TestCase):
  def test_steady_curve(self):
    k = 0.002
    dist = (V * T[:CONTROL_N]).tolist()
    psis = [k * d for d in dist]
    for delay in (0.3, 0.0):  # 0: no delay learned yet
      c, limited = lag_adjusted_curvature(V, psis, [k] * CONTROL_N, dist, 0.0, delay)
      self.assertAlmostEqual(c, k, places=6)
      self.assertFalse(limited)

  def test_limits(self):
    dist = (V * T[:CONTROL_N]).tolist()
    c, _ = lag_adjusted_curvature(V, [1.0] * CONTROL_N, [0.0] * CONTROL_N, dist, 0.0, 0.3)
    self.assertAlmostEqual(c, 5.0 / V ** 2 * 0.05)  # the jerk limit over one model step
    c, limited = lag_adjusted_curvature(V, [], [], [], 0.0, 0.3)  # no plan
    self.assertEqual((c, limited), (0.0, False))


class FakePM:
  def __init__(self):
    self.sent = []

  def send(self, name, msg):
    self.sent.append(msg.as_reader() if hasattr(msg, "as_reader") else msg)


class FakeSM(dict):
  def all_checks(self, *a):
    return True


class TestPlanner(unittest.TestCase):
  def setUp(self):
    try:
      from openpilot.selfdrive.controls.lib.lateral_mpc_lib.lat_mpc import LateralMpc  # noqa: F401
    except Exception as e:  # needs the scons build
      raise unittest.SkipTest(f"lateral MPC not built: {e}") from None
    from opendbc.car.hyundai.interface import CarInterface
    from s20.controls.lane_planner import LanePlanner
    self.settings = Settings(enabled=False)
    self.settings.lane_lines = True
    self.lp = LanePlanner(CarInterface.get_non_essential_params("HYUNDAI_GENESIS"), self.settings)

  def run_plan(self, md, n=20):
    cs = log.ControlsState.new_message()
    sm = FakeSM(modelV2=md, controlsState=cs)
    pm = FakePM()
    for _ in range(n):
      self.lp.update(sm)
      self.lp.publish(sm, pm)
    return pm.sent[-1].s20LanePlan

  def curvature(self, plan):
    return lag_adjusted_curvature(V, plan.psis, plan.curvatures, plan.distances, 0.0, 0.3)[0]

  def test_steers_to_the_centre(self):
    plan = self.run_plan(model())  # the centre 0.5 m to the left
    self.assertTrue(plan.useLaneLines and plan.mpcSolutionValid)
    self.assertEqual(len(plan.psis), CONTROL_N)
    self.assertAlmostEqual(plan.laneProb, 1.0)
    self.assertLess(self.curvature(plan), -1e-5)  # left
    plan = self.run_plan(model(left=-1.35, right=2.35))  # now 0.5 m to the right
    self.assertGreater(self.curvature(plan), 1e-5)

  def test_centred_goes_straight(self):
    plan = self.run_plan(model(left=-1.85, right=1.85))
    self.assertAlmostEqual(self.curvature(plan), 0.0, places=5)

  def test_follows_the_model_curve(self):
    k = 0.002
    plan = self.run_plan(model(left=-1.85, right=1.85, probs=(0., 0.), k=k), n=40)  # no lines: the model's path
    self.assertAlmostEqual(plan.laneProb, 0.0)
    self.assertAlmostEqual(self.curvature(plan), k, delta=0.2 * k)

  def test_off(self):
    self.settings.lane_lines = False
    plan = self.run_plan(model(), n=2)
    self.assertFalse(plan.useLaneLines)
    self.assertEqual(len(plan.psis), 0)


if __name__ == "__main__":
  unittest.main()
