"""s20: the radar SCC's ACC target (SCC11) as the radar lead on the Genesis DH (panda bus 1 = M-CAN, no radar points):
opendbc's hyundai radar_interface (opendbc_s20.patch) and radard's get_scc_target_lead."""
import os
import unittest
from types import SimpleNamespace as NS

from opendbc.can.packer import CANPacker
from opendbc.car import Bus, structs
from opendbc.car.hyundai.radar_interface import RadarInterface
from opendbc.car.hyundai.values import CAR, DBC, HyundaiFlags


def dh_cp(op_long=False, camera_scc=True):
  CP = structs.CarParams()
  CP.brand = "hyundai"
  CP.carFingerprint = CAR.HYUNDAI_GENESIS
  CP.flags = int(HyundaiFlags.LEGACY) | (int(HyundaiFlags.CAMERA_SCC) if camera_scc else 0)
  CP.radarUnavailable = True
  CP.openpilotLongitudinalControl = op_long
  return CP


class TestSccTargetRadar(unittest.TestCase):
  def setUp(self):
    self._env = os.environ.get("S20_BUS1_MCAN")
    os.environ["S20_BUS1_MCAN"] = "1"
    self.packer = CANPacker(DBC[CAR.HYUNDAI_GENESIS][Bus.pt])
    self.t = 0

  def tearDown(self):
    if self._env is None:
      os.environ.pop("S20_BUS1_MCAN", None)
    else:
      os.environ["S20_BUS1_MCAN"] = self._env

  def scc11(self, bus=2, status=1, dist=30.0, lat=0.4, rel=-2.0):
    addr, dat, _ = self.packer.make_can_msg("SCC11", bus, {"MainMode_ACC": 1, "ACC_ObjStatus": status, "ACC_ObjDist": dist,
                                                          "ACC_ObjLatPos": lat, "ACC_ObjRelSpd": rel})
    self.t += 10_000_000
    return [(self.t, [(addr, dat, bus)])]

  def run_calls(self, ri, n, **kw):
    out = None
    for _ in range(n):
      r = ri.update(self.scc11(**kw))
      out = r if r is not None else out
    return out

  def test_off_without_mcan_env(self):
    os.environ["S20_BUS1_MCAN"] = "0"
    self.assertFalse(RadarInterface(dh_cp()).scc_target)

  def test_off_when_radar_replaced(self):
    # openpilot long without the SCC harness: SCC11 on bus 0 is openpilot's own
    self.assertFalse(RadarInterface(dh_cp(op_long=True, camera_scc=False)).scc_target)
    self.assertTrue(RadarInterface(dh_cp(op_long=True, camera_scc=True)).scc_target)

  def test_target_track_20hz(self):
    ri = RadarInterface(dh_cp())
    self.assertTrue(ri.scc_target)
    outs = [ri.update(self.scc11()) for _ in range(10)]
    self.assertEqual(sum(o is not None for o in outs), 2)  # 100 Hz calls -> 20 Hz radarTracks
    rd = [o for o in outs if o is not None][-1]
    self.assertEqual(len(rd.points), 1)
    pt = rd.points[0]
    self.assertAlmostEqual(pt.dRel, 30.0, places=1)
    self.assertAlmostEqual(pt.vRel, -2.0, places=1)
    self.assertAlmostEqual(pt.yRel, -0.4, places=1)

  def test_wrong_bus_ignored(self):
    ri = RadarInterface(dh_cp())
    rd = self.run_calls(ri, 10, bus=0)
    self.assertEqual(len(rd.points), 0)

  def test_jump_is_new_track_and_lost_target_removed(self):
    ri = RadarInterface(dh_cp())
    first = self.run_calls(ri, 5, dist=30.0).points[0].trackId
    self.assertEqual(self.run_calls(ri, 5, dist=29.0).points[0].trackId, first)
    self.assertNotEqual(self.run_calls(ri, 5, dist=12.0).points[0].trackId, first)
    self.assertEqual(len(self.run_calls(ri, 5, status=0).points), 0)


class TestSccTargetLead(unittest.TestCase):
  def setUp(self):
    from openpilot.selfdrive.controls.radard import KalmanParams, Track, get_lead
    from openpilot.common.realtime import DT_MDL
    self.get_lead = get_lead
    self.track = Track(7, 20.0, KalmanParams(DT_MDL))
    self.track.update(30.0, 0.0, -2.0, 20.0)

  def lead_msg(self, x, prob):
    return NS(x=[x], y=[0.], v=[18.], a=[0.], xStd=[1.], yStd=[1.], vStd=[1.], prob=prob)

  def test_radar_target_without_vision(self):
    lead = self.get_lead(22., True, {7: self.track}, self.lead_msg(0., 0.1), 22., 0.1, scc_target=True)
    self.assertTrue(lead['present'] and lead['radar'])
    self.assertAlmostEqual(lead['dRel'], 30.0)

  def test_matching_vision_keeps_radar(self):
    lead = self.get_lead(22., True, {7: self.track}, self.lead_msg(31.5, 0.9), 22., 0.9, scc_target=True)
    self.assertTrue(lead['radar'])

  def test_closer_cut_in_seen_by_camera_wins(self):
    lead = self.get_lead(22., True, {7: self.track}, self.lead_msg(12., 0.9), 22., 0.9, scc_target=True)
    self.assertFalse(lead['radar'])
    self.assertLess(lead['dRel'], 15.)

  def test_no_target_falls_back_to_vision(self):
    lead = self.get_lead(22., True, {}, self.lead_msg(25., 0.9), 22., 0.9, scc_target=True)
    self.assertTrue(lead['present'])
    self.assertFalse(lead['radar'])
    self.assertFalse(self.get_lead(22., True, {}, self.lead_msg(25., 0.2), 22., 0.2, scc_target=True)['present'])


if __name__ == "__main__":
  unittest.main()
