"""a lead closing in lowers the cruise speed early (s20/controls/lead_speed.py, S20LeadSlowdown) and the one-time
default change of S20NaviSpeedCtrl (params_extra.DEFAULT_CHANGES)"""
import os
import tempfile
import unittest
from types import SimpleNamespace

from s20.controls.lead_speed import SPEED_MIN, LeadSlowdown, lead_target
from s20.navi import params_extra

DT = 0.05
KPH = 1 / 3.6


def lead(d, v_rel, present=True):
  return SimpleNamespace(present=present, dRel=d, vRel=v_rel)


class TestLeadTarget(unittest.TestCase):
  def test_closing_lead(self):
    # 25 m/s, lead 45 m ahead closing at 8 m/s: 25 - 1.2 * 64 / 40
    self.assertAlmostEqual(lead_target(25., lead(45., -8.)), 25. - 1.2 * 64 / 40)

  def test_not_closing(self):
    self.assertIsNone(lead_target(25., lead(45., -0.9)))   # slower than 1 m/s
    self.assertIsNone(lead_target(25., lead(45., 2.)))     # pulling away
    self.assertIsNone(lead_target(25., lead(45., -8., present=False)))
    self.assertIsNone(lead_target(25., None))

  def test_range(self):
    self.assertIsNone(lead_target(25., lead(4., -8.)))           # inside the 5 m offset
    self.assertIsNone(lead_target(25., lead(5. + 2 * 22. + 1, -2.)))  # past 22 s of the closing speed
    self.assertIsNotNone(lead_target(25., lead(5. + 2 * 22. - 1, -2.)))

  def test_lowest(self):
    self.assertEqual(lead_target(10., lead(8., -6.)), SPEED_MIN)


class TestLeadSlowdown(unittest.TestCase):
  def test_passes_without_lead(self):
    s = LeadSlowdown(DT)
    for _ in range(50):
      self.assertEqual(s.update(30., 25., None), 30.)
    self.assertIsNone(s.cap)

  def test_starts_at_speed_plus_3_and_follows(self):
    s = LeadSlowdown(DT)
    v_set, v = 100 * KPH, 25.
    out = s.update(v_set, v, lead(45., -8.))
    target = lead_target(v, lead(45., -8.))
    start = v + 3 * KPH
    self.assertAlmostEqual(out, start + (1 - __import__("math").exp(-DT)) * (target - start), places=6)
    for _ in range(200):  # 10 s, same lead: settles at the target
      out = s.update(v_set, v, lead(45., -8.))
    self.assertAlmostEqual(out, target, places=3)

  def test_set_speed_below_target(self):
    s = LeadSlowdown(DT)
    self.assertEqual(s.update(20., 25., lead(45., -8.)), 20.)  # the set speed is lower already

  def test_comes_back_and_lets_go(self):
    s = LeadSlowdown(DT)
    v_set = 30.
    for _ in range(100):
      s.update(v_set, 25., lead(45., -8.))
    low = s.update(v_set, 25., lead(45., -8.))
    out = s.update(v_set, 25., lead(45., 0.))  # stopped closing
    self.assertGreater(out, low)
    self.assertLess(out, v_set)
    for _ in range(400):
      out = s.update(v_set, 25., lead(45., 0.))
    self.assertEqual(out, v_set)
    self.assertIsNone(s.cap)

  def test_driver_lowers_set_speed_at_once(self):
    s = LeadSlowdown(DT)
    for _ in range(20):
      s.update(30., 25., lead(45., -8.))
    self.assertEqual(s.update(15., 25., lead(45., -8.)), 15.)

  def test_disabled_resets(self):
    s = LeadSlowdown(DT)
    for _ in range(20):
      s.update(30., 25., lead(45., -8.))
    self.assertEqual(s.update(30., 25., lead(45., -8.), enabled=False), 30.)
    self.assertIsNone(s.cap)
    self.assertFalse(s.limited)


class TestPlannerLeadSlowdown(unittest.TestCase):
  """the planner's cruise accel eases off for a closing lead with the setting on"""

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

  def a_cruise(self, on):
    s20, self.lp.S20 = self.lp.S20, True
    try:
      p = self.lp.LongitudinalPlanner(self.CP, init_v=25.)
    finally:
      self.lp.S20 = s20
    p.s20_navi.settings = dict(p.s20_navi.settings, S20LeadSlowdown=on, S20NaviSpeedCtrl=0)
    p.s20_navi.last_settings = float("inf")
    p.s20_mode.get_int = lambda k: 3
    log = self.log
    rs = log.RadarState()
    rs.leadOne = log.RadarState.LeadData(present=True, dRel=60., vRel=-8., vLead=17., vLeadK=17., radar=True)
    md = log.ModelDataV2()
    t = [0., 2., 4., 6., 8., 10.]
    md.position.t = t
    md.position.x = [25. * x for x in t]
    md.position.y = [0.] * 6
    md.velocity.x = [25.] * 6
    md.orientationRate.z = [0.] * 6
    md.action.desiredAcceleration = 0.5
    from openpilot.selfdrive.modeld.constants import ModelConstants as MC
    for j, ld in enumerate(md.init('leadsV3', len(MC.LEAD_T_OFFSETS))):  # the model sees no lead (the radar does)
      ld.prob, ld.probTime, ld.t = 0., MC.LEAD_T_OFFSETS[j], MC.LEAD_T_IDXS
      ld.x, ld.v, ld.a = [200.] * len(MC.LEAD_T_IDXS), [25.] * len(MC.LEAD_T_IDXS), [0.] * len(MC.LEAD_T_IDXS)
    sm = {
      'radarState': rs,
      'modelV2': md,
      'carState': self.structs.CarState(vEgo=25., vEgoCluster=25., vCruise=120., aEgo=0.),
      'controlsState': log.ControlsState(longControlState=self.pid),
      'selfdriveState': log.SelfdriveState(personality=1),
      'vehicleParameters': log.VehicleParameters(),
    }
    for _ in range(20):
      p.update(sm)
    return p.a_cruise

  def test_eases_off(self):
    on, off = self.a_cruise(1), self.a_cruise(0)
    self.assertGreater(off, 0.5)       # off: the cruise path still speeds up toward 120 km/h
    self.assertLess(on, 0.2)           # on: it holds back (the cruise speed is near the current speed and falling)



class TestDefaultChanges(unittest.TestCase):
  def test_navi_speed_ctrl_on_once(self):
    self.assertEqual(params_extra.DEFAULTS["S20NaviSpeedCtrl"], 1)
    with tempfile.TemporaryDirectory() as d:
      params_extra.put_int("S20NaviSpeedCtrl", 0, d)  # the old default, written by manager
      params_extra.migrate(d)
      self.assertEqual(params_extra.get_int("S20NaviSpeedCtrl", d), 1)
      with open(os.path.join(d, params_extra.VERSION_KEY)) as f:
        self.assertEqual(f.read(), str(len(params_extra.DEFAULT_CHANGES)))
      params_extra.put_int("S20NaviSpeedCtrl", 0, d)  # the driver turns it off: it stays off
      params_extra.migrate(d)
      self.assertEqual(params_extra.get_int("S20NaviSpeedCtrl", d), 0)

  def test_fresh_install(self):
    with tempfile.TemporaryDirectory() as d:
      params_extra.migrate(d)
      self.assertEqual(params_extra.get_int("S20NaviSpeedCtrl", d), 1)

  def test_lead_slowdown_default(self):
    self.assertEqual(params_extra.DEFAULTS["S20LeadSlowdown"], 1)


if __name__ == "__main__":
  unittest.main()
