import unittest

from s20.controls.lat_smooth import low_speed_tau


class TestLatSmooth(unittest.TestCase):
  def test_straight_at_low_speed(self):
    self.assertAlmostEqual(low_speed_tau(3.0, 0.001, 0.0), 0.16)
    self.assertAlmostEqual(low_speed_tau(6.5, 0.0, 0.0), 0.08)
    self.assertEqual(low_speed_tau(8.0, 0.0, 0.0), 0.0)
    self.assertEqual(low_speed_tau(20.0, 0.0, 0.0), 0.0)

  def test_no_extra_smoothing_in_a_turn(self):
    self.assertEqual(low_speed_tau(3.0, 0.1, 0.1), 0.0)          # intersection, radius 10 m
    self.assertEqual(low_speed_tau(3.0, 0.0, -0.02), 0.0)        # coming out of a turn: the previous one counts too
    self.assertEqual(low_speed_tau(3.0, -0.015, 0.0), 0.0)
    self.assertAlmostEqual(low_speed_tau(3.0, 0.0105, 0.0), 0.08)  # half way

  def test_modeld_uses_it(self):
    try:
      import numpy as np
      from openpilot.selfdrive.modeld import modeld
      from openpilot.cereal import log
    except Exception as e:  # noqa: BLE001  (needs the native build: tinygrad, msgq)
      raise unittest.SkipTest(f"modeld not importable: {e}") from None
    saved = modeld.S20_LOW_SPEED_LAT_SMOOTH
    modeld.S20_LOW_SPEED_LAT_SMOOTH = True
    try:
      v = 3.0
      prev = log.ModelDataV2.Action(desiredCurvature=0.0)
      # straight: a small jitter is damped more than master's smoothing
      out = {"action": np.array([[0.002 * v ** 2, 0.0]], dtype=np.float32)}
      straight = modeld.get_action_from_model(out, prev, 0.3, 0.3, v).desiredCurvature
      self.assertLess(straight, 0.002 * 0.5)
      # turn: the request comes through as without the extra smoothing
      out = {"action": np.array([[0.1 * v ** 2, 0.0]], dtype=np.float32)}
      turn = modeld.get_action_from_model(out, prev, 0.3, 0.3, v).desiredCurvature
      modeld.S20_LOW_SPEED_LAT_SMOOTH = False
      plain = modeld.get_action_from_model(out, prev, 0.3, 0.3, v).desiredCurvature
      self.assertAlmostEqual(turn, plain, places=6)
    finally:
      modeld.S20_LOW_SPEED_LAT_SMOOTH = saved


if __name__ == "__main__":
  unittest.main()
