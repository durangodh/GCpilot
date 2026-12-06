"""
Integration: the real controlsd with the DH CarParams: S20PathFactor scales the model's desired curvature while steering
(96: 4 % less, 100: as the model asks); with lane line mode (s20LanePlan from plannerd) it steers by the lane plan
instead. Needs the native build.
"""
import time, unittest

try:
  import openpilot.cereal.messaging as messaging
  from openpilot.common.params import Params
  from openpilot.common.prefix import OpenpilotPrefix
  HAVE_NATIVE = True
except Exception:  # noqa: BLE001
  HAVE_NATIVE = False


class Fixed:
  def __init__(self, **kw):
    from s20.controls.carrot_lat import DEFAULTS
    self.v = dict(DEFAULTS, **kw)

  def get(self):
    return self.v


@unittest.skipUnless(HAVE_NATIVE, "needs msgq / params built")
class TestPathFactorControlsd(unittest.TestCase):
  def setUp(self):
    self.prefix = OpenpilotPrefix()
    self.prefix.__enter__()

  def tearDown(self):
    self.prefix.__exit__(None, None, None)

  def desired(self, settings, curvature=0.001, active=True, n=40, lane=None):
    """lane: (useLaneLines, mpcSolutionValid, the plan's curvature) sent as s20LanePlan"""
    from openpilot.selfdrive.controls.controlsd import Controls
    from s20.tests.test_mad_card import dh_interface
    ci, _ = dh_interface()
    Params().put("CarParams", ci.CP.to_bytes())
    c = Controls()
    c.carrot_lat = settings
    pm = messaging.PubMaster(["selfdriveState", "carState", "modelV2", "s20LanePlan"])
    time.sleep(0.2)
    for _ in range(n):
      ss = messaging.new_message("selfdriveState")
      ss.selfdriveState.enabled = ss.selfdriveState.active = active
      pm.send("selfdriveState", ss)
      cs = messaging.new_message("carState")
      cs.carState.vEgo = 20.
      cs.carState.canValid = True
      pm.send("carState", cs)
      md = messaging.new_message("modelV2")
      md.modelV2.action.desiredCurvature = curvature
      pm.send("modelV2", md)
      if lane is not None:
        from openpilot.selfdrive.controls.lib.drive_helpers import CONTROL_N
        from openpilot.selfdrive.modeld.constants import ModelConstants
        lp = messaging.new_message("s20LanePlan", valid=True)
        use, ok, k = lane
        dist = [20. * t for t in ModelConstants.T_IDXS[:CONTROL_N]]
        lp.s20LanePlan.useLaneLines, lp.s20LanePlan.mpcSolutionValid = use, ok
        lp.s20LanePlan.distances, lp.s20LanePlan.psis = dist, [k * d for d in dist]
        lp.s20LanePlan.curvatures = [k] * CONTROL_N
        pm.send("s20LanePlan", lp)
      time.sleep(0.01)
      c.sm.update(0)
      CC, lac_log = c.state_control()
      c.publish(CC, lac_log)
    return c.desired_curvature

  def test_scaled(self):
    self.assertAlmostEqual(self.desired(Fixed()), 0.00096, places=7)
    self.assertAlmostEqual(self.desired(Fixed(S20PathFactor=100)), 0.001, places=7)
    self.assertAlmostEqual(self.desired(Fixed(S20PathFactor=105)), 0.00105, places=7)

  def test_not_steering_follows_the_wheel(self):
    self.assertAlmostEqual(self.desired(Fixed(), active=False), 0.0, places=7)  # the measured curvature, unscaled

  def test_lane_plan(self):
    self.assertAlmostEqual(self.desired(Fixed(), lane=(True, True, -0.002), n=80), -0.002 * 0.96, places=7)
    self.assertAlmostEqual(self.desired(Fixed(), lane=(False, True, -0.002)), 0.00096, places=7)  # mode off: the model
    self.assertAlmostEqual(self.desired(Fixed(), lane=(True, False, -0.002)), 0.00096, places=7)  # not solved: the model
    self.assertAlmostEqual(self.desired(Fixed(), active=False, lane=(True, True, -0.002)), 0.0, places=7)

  def test_off_without_settings(self):
    self.assertAlmostEqual(self.desired(None), 0.001, places=7)  # not an S20: master


if __name__ == "__main__":
  unittest.main()
