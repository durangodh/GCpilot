"""longitudinal_planner with the driving mode: FAST (or the signal stop setting off) leaves the model's red-light stop
out and keeps its curve slowing (s20/controls/signal_stop.py SignalSkip, drive_mode.py)"""
import unittest

DT = 0.05


class TestPlannerSignal(unittest.TestCase):
  def setUp(self):
    try:
      from openpilot.cereal import log
      from opendbc.car import structs
      from opendbc.car.honda.interface import CarInterface
      from opendbc.car.honda.values import CAR
      import openpilot.selfdrive.controls.lib.longitudinal_planner as lp
      from openpilot.selfdrive.controls.lib.longcontrol import LongCtrlState
    except Exception as e:  # needs the native build
      raise unittest.SkipTest(f"planner not importable: {e}") from None
    self.log, self.structs, self.lp, self.pid = log, structs, lp, LongCtrlState.pid
    self.CP = CarInterface.get_non_essential_params(CAR.HONDA_CIVIC)

  def planner(self, mode, signal_on=1):
    s20, self.lp.S20 = self.lp.S20, True
    try:
      p = self.lp.LongitudinalPlanner(self.CP, init_v=12.)
    finally:
      self.lp.S20 = s20
    p.s20_mode.get_int = lambda k: mode
    p.s20_navi.settings = dict(p.s20_navi.settings, S20SignalStopGo=signal_on)
    p.s20_navi.last_settings = float("inf")  # keep it
    return p

  def msgs(self, stop=True, curve=False, waiting=False):
    log = self.log
    md = log.ModelDataV2()
    t = [0., 2., 4., 6., 8., 10.]
    md.position.t = t
    md.position.x = [0., 20., 40., 52., 58., 60.] if stop else [0., 24., 48., 72., 96., 120.]
    md.position.y = [0., 0., 0., 0., 0.1, 0.2]
    md.velocity.x = [12., 8., 5., 2., 0.5, 0.5] if stop else [12.] * 6
    md.orientationRate.z = [0.3] * 6 if curve else [0.] * 6   # 12 m/s x 0.3 rad/s: 3.6 m/s^2 sideways
    md.action.desiredAcceleration = -2.0 if stop else 0.5
    if waiting:  # standing at the light
      md.position.x, md.velocity.x = [0., 1., 2., 3., 4., 5.], [0.] * 6
      md.action.desiredAcceleration, md.action.shouldStop = -0.5, True
    from openpilot.selfdrive.modeld.constants import ModelConstants as MC
    for j, ld in enumerate(md.init('leadsV3', len(MC.LEAD_T_OFFSETS))):  # no lead
      ld.prob, ld.probTime, ld.t = 0., MC.LEAD_T_OFFSETS[j], MC.LEAD_T_IDXS
      ld.x, ld.v, ld.a = [200.] * len(MC.LEAD_T_IDXS), [12.] * len(MC.LEAD_T_IDXS), [0.] * len(MC.LEAD_T_IDXS)
    return {
      'radarState': log.RadarState(),
      'modelV2': md,
      'carState': self.structs.CarState(vEgo=0. if waiting else 12., vCruise=80., standstill=waiting),
      'controlsState': log.ControlsState(longControlState=self.pid),
      'selfdriveState': log.SelfdriveState(personality=1),
      'vehicleParameters': log.VehicleParameters(),
    }

  def run_for(self, p, n, **kw):
    sm = self.msgs(**kw)
    for _ in range(n):
      p.update(sm)
    return p.output_a_target

  def test_fast_drives_through_the_light_norm_stops(self):
    self.assertLess(self.run_for(self.planner(3), 10), -1.0)         # NORM: the model stops for it
    self.assertGreater(self.run_for(self.planner(4), 10), 0.)        # FAST: the set speed
    self.assertGreater(self.run_for(self.planner(3, signal_on=0), 10), 0.)  # the setting off: the same

  def test_fast_never_starts_into_the_light(self):
    p = self.planner(4)
    self.assertLessEqual(self.run_for(p, 40, waiting=True), 0.)       # standing: the model holds it
    self.assertTrue(p.output_should_stop)

  def test_curve_slowing_stays(self):
    p = self.planner(4)
    self.assertGreater(self.run_for(p, 10, stop=False), 0.)
    # not a light: the model's own speed with its curve slowing stays in FAST too
    self.assertLess(self.run_for(self.planner(4), 20, stop=False, curve=True),
                    self.run_for(self.planner(4), 20, stop=False))
    # a light skipped in a curve: the curve slowing (CurveSpeed) still applies on the set speed
    on_curve = self.run_for(self.planner(4), 20, curve=True)   # 1 s: CurveSpeed's -0.5 offset in place
    straight = self.run_for(self.planner(4), 20)
    self.assertLess(on_curve, straight - 0.3)


if __name__ == "__main__":
  unittest.main()
