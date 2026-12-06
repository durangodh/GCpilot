"""opendbc_s20.patch, hyundai carcontroller: steering torque limited in fractions and rounded only when sent, the Genesis
DH releasing at 5.5 per frame (sent as 5 or 6); every sent value still passes the panda's DH safety (409, up 3, down 7)."""
import random
import unittest
from types import SimpleNamespace

from opendbc.car.hyundai.carcontroller import apply_driver_steer_torque_limits_float, send_torque
from opendbc.car.hyundai.interface import CarInterface
from opendbc.car.hyundai.values import CAR, CarControllerParams, HyundaiSafetyFlags
from opendbc.car.lateral import apply_driver_steer_torque_limits
from opendbc.car.structs import CarParams


def dh_params():
  return CarControllerParams(CarInterface.get_non_essential_params(CAR.HYUNDAI_GENESIS))


def run(limits, targets, driver):
  """targets/driver per frame -> the sent torques"""
  last, sent = 0., []
  for t, d in zip(targets, driver, strict=True):
    last = apply_driver_steer_torque_limits_float(t, last, d, limits)
    sent.append(send_torque(last))
  return sent


class TestTorqueFloat(unittest.TestCase):
  def test_dh_limits(self):
    p = dh_params()
    self.assertEqual((p.STEER_MAX, p.STEER_DELTA_UP, p.STEER_DELTA_DOWN, p.STEER_DELTA_DOWN_DRIVER), (409, 3, 5.5, 7))

  def test_rounding(self):
    self.assertEqual([send_torque(x) for x in (0.49, 0.5, -0.5, -0.51, 5.5, -5.5, 3.)], [0, 1, 0, -1, 6, -5, 3])

  def test_whole_steps_same_as_the_integer_limiter(self):
    limits = SimpleNamespace(STEER_MAX=384, STEER_DELTA_UP=3, STEER_DELTA_DOWN=7, STEER_DRIVER_ALLOWANCE=50,
                             STEER_DRIVER_MULTIPLIER=2, STEER_DRIVER_FACTOR=1)
    rnd = random.Random(1)
    last_i, last_f = 0, 0.
    for _ in range(3000):
      target, driver = rnd.randint(-450, 450), rnd.randint(-200, 200)
      last_i = apply_driver_steer_torque_limits(target, last_i, driver, limits)
      last_f = apply_driver_steer_torque_limits_float(target, last_f, driver, limits)
      self.assertEqual(last_i, send_torque(last_f))

  def test_softer_release(self):
    sent = run(dh_params(), [300.] * 100 + [0.] * 100, [0] * 200)
    self.assertEqual(sent[99], 300)
    release = sent[99:]
    self.assertEqual(release.index(0), 55)  # 300 / 5.5, the integer limiter took 43 frames (7)
    steps = [a - b for a, b in zip(release[:55], release[1:56], strict=True)]
    self.assertEqual(set(steps[:-1]), {5, 6})
    self.assertEqual(steps[-1], 3)  # the rest

  def test_driver_override_full_rate(self):
    # the driver steers against 300: its limit is 409 + (50 - 200) * 2 = 109, 7 a frame down to it
    p = dh_params()
    sent = run(p, [300.] * 100 + [300.] * 30, [0] * 100 + [-200] * 30)
    limit = p.STEER_MAX + (p.STEER_DRIVER_ALLOWANCE - 200) * p.STEER_DRIVER_MULTIPLIER
    self.assertEqual(sent[100:105], [293, 286, 279, 272, 265])
    self.assertEqual(sent[-1], limit)

  def test_rises_as_before(self):
    sent = run(dh_params(), [409.] * 200, [0] * 200)
    self.assertEqual(sent[:3], [3, 6, 9])
    self.assertEqual(sent[-1], 409)


class TestTorqueFloatPanda(unittest.TestCase):
  """the sent values against the DH's panda safety (hyundaiLegacy, CAMERA_SCC | S20_TORQUE_409)"""

  def setUp(self):
    try:
      from opendbc.safety.tests.libsafety import libsafety_py
      import opendbc.safety.tests.common as common
    except Exception as e:  # needs a C compiler
      raise unittest.SkipTest(f"libsafety: {e}") from None
    self.safety = libsafety_py.libsafety
    self.packer = common.CANPackerSafety("hyundai_can_generated")
    self.safety.set_safety_hooks(CarParams.SafetyModel.hyundaiLegacy,
                                 int(HyundaiSafetyFlags.CAMERA_SCC | HyundaiSafetyFlags.S20_TORQUE_409))
    self.safety.init_tests()
    self.safety.set_controls_allowed(True)

  def driver(self, torque):
    self.assertTrue(self.safety.safety_rx_hook(self.packer.make_can_msg_safety("MDPS12", 0, {"CR_Mdps_StrColTq": torque})))

  def lkas(self, torque):
    msg = self.packer.make_can_msg_safety("LKAS11", 0, {"CR_Lkas_StrToqReq": torque, "CF_Lkas_ActToi": 1})
    return self.safety.safety_tx_hook(msg)

  def check(self, targets, driver):
    p = dh_params()
    last = 0.
    for i, (t, d) in enumerate(zip(targets, driver, strict=True)):
      self.safety.set_timer(i * 10000)  # 100 Hz
      self.driver(d)
      last = apply_driver_steer_torque_limits_float(t, last, d, p)
      self.assertTrue(self.lkas(send_torque(last)), (i, t, d, last))
      self.assertTrue(self.safety.get_controls_allowed())

  def test_full_swings(self):
    n = 400
    self.check(([409.] * n + [-409.] * n) * 3, [0] * n * 6)

  def test_random_with_driver(self):
    rnd = random.Random(7)
    targets, driver, t, d = [], [], 0., 0
    for i in range(20000):
      if i % rnd.randint(5, 60) == 0:
        t = rnd.uniform(-450., 450.)
        d = int(rnd.choice((0, 0, rnd.uniform(-250, 250))))
      targets.append(t + rnd.uniform(-2., 2.))
      driver.append(d)
    self.check(targets, driver)

  def test_crossing_zero_near_half(self):
    self.check([0.6, 0.5, -0.5, -0.51, 4., -4., 8., -8.] * 50, [0] * 400)


if __name__ == "__main__":
  unittest.main()
