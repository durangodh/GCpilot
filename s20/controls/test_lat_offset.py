import tempfile, unittest

import numpy as np

from s20.navi import params_extra
from s20.controls.lat_offset import LatOffset, curvature_bias


class TestLatOffset(unittest.TestCase):
  def test_bias_reaches_the_offset_30m_ahead(self):
    k = curvature_bias(10)  # 10 cm left
    self.assertAlmostEqual(-k * 30.0 ** 2 / 2, 0.10, places=6)  # y (+ right) = k x^2 / 2 at 30 m: 10 cm left
    self.assertGreater(curvature_bias(-10), 0)  # right: + curvature

  def test_left_is_minus_curvature_like_the_controls(self):
    # controlsd: curvature = -VehicleModel curvature (ISO, + = left wheel angle); a left offset steers left
    from opendbc.car.hyundai.interface import CarInterface
    from opendbc.car.vehicle_model import VehicleModel
    import math
    VM = VehicleModel(CarInterface.get_non_essential_params("HYUNDAI_GENESIS"))
    controls_curvature_left_wheel = -VM.calc_curvature(math.radians(10), 20.0, 0.0)
    self.assertEqual(np.sign(curvature_bias(10)), np.sign(controls_curvature_left_wheel))

  def test_saved_value_flipped_once(self):
    with tempfile.TemporaryDirectory() as d:
      with open(f"{d}/{params_extra.VERSION_KEY}", "w") as f:
        f.write("1")  # the first change was done already
      params_extra.put_int("LatOffsetCm", 5, d)  # set when + moved the car right
      params_extra.migrate(d)
      self.assertEqual(params_extra.get_int("LatOffsetCm", d), -5)  # still right
      params_extra.migrate(d)
      self.assertEqual(params_extra.get_int("LatOffsetCm", d), -5)  # once
    with tempfile.TemporaryDirectory() as d:
      params_extra.migrate(d)  # a fresh install: nothing saved, stays 0
      self.assertEqual(params_extra.get_int("LatOffsetCm", d), 0)

  def test_setting_clamped_and_off_without_s20(self):
    with tempfile.TemporaryDirectory() as d:
      params_extra._dir = d
      try:
        with open(f"{d}/LatOffsetCm", "w") as f:
          f.write("40")
        self.assertEqual(LatOffset(enabled=True).get(), 15)
        self.assertEqual(LatOffset(enabled=False).get(), 0)
      finally:
        params_extra._dir = None

  def test_modeld_action(self):
    try:
      from openpilot.selfdrive.modeld.modeld import get_action_from_model
      from openpilot.cereal import log
    except Exception as e:  # noqa: BLE001  (needs the native build: tinygrad, msgq)
      raise unittest.SkipTest(f"modeld not importable: {e}") from None
    out = {"action": np.array([[0.0, 0.0]], dtype=np.float32)}
    prev = log.ModelDataV2.Action(desiredCurvature=0.0)
    base = get_action_from_model(out, prev, 0.3, 0.3, 20.0).desiredCurvature
    off = get_action_from_model(out, prev, 0.3, 0.3, 20.0, 10).desiredCurvature
    self.assertAlmostEqual(off - base, curvature_bias(10), places=7)
    # stopped: the held curvature does not grow frame by frame
    held = log.ModelDataV2.Action(desiredCurvature=0.001)
    for _ in range(50):
      held = get_action_from_model(out, held, 0.3, 0.3, 0.0, 10)
    self.assertAlmostEqual(held.desiredCurvature, 0.001, places=7)


if __name__ == "__main__":
  unittest.main()
