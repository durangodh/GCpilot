"""opendbc_s20.patch, hyundaican create_acc_commands_radar_copy (Genesis DH, SCC harness, openpilot longitudinal):
the SCC state as g_blinker's create_scc11 / create_scc12 send it"""
import unittest
from types import SimpleNamespace

from opendbc.can import CANPacker, CANParser
from opendbc.car.hyundai import hyundaican
from opendbc.car.hyundai.values import DBC, CAR
from opendbc.car import Bus

DBC_NAME = DBC[CAR.HYUNDAI_GENESIS][Bus.pt]
SCC11 = {"MainMode_ACC": 1, "VSetDis": 0, "SCCInfoDisplay": 4, "ObjValid": 1, "ACC_ObjStatus": 1, "ACC_ObjDist": 12.0,
         "TauGapSet": 4, "AliveCounterACC": 0, "DriverAlertDisplay": 0, "Navi_SCC_Camera_Act": 0}
SCC12 = {"ACCMode": 0, "StopReq": 0, "aReqRaw": 0., "aReqValue": 0., "CR_VSM_DecCmd": 0, "AEB_CmdAct": 0,
         "AEB_StopReq": 0, "CR_VSM_Alive": 0, "CR_VSM_ChkSum": 0}


def hud(lead=False):
  return SimpleNamespace(leadDistanceBars=2, leadVisible=lead)


class TestSccRadarCopy(unittest.TestCase):
  def setUp(self):
    self.packer = CANPacker(DBC_NAME)

  def send(self, enabled=True, long_active=True, accel=1.0, stop_req=False, override=False, braking=False, lead=False,
           scc12=None):
    msgs = hyundaican.create_acc_commands_radar_copy(self.packer, enabled, long_active, accel, 1.0, 3, hud(lead), 50,
                                                     stop_req, override, braking, dict(SCC11), dict(scc12 or SCC12),
                                                     None)
    cp = CANParser(DBC_NAME, [("SCC11", 0), ("SCC12", 0)], 0)
    cp.update([(0, [(a, d, b) for a, d, b in msgs])])
    return cp.vl["SCC11"], (cp.vl["SCC12"] if any(a == 0x421 for a, _, _ in msgs) else None)

  def test_steering_only_shows_main_and_speed(self):
    scc11, scc12 = self.send(long_active=False)
    self.assertEqual((scc11["MainMode_ACC"], scc11["VSetDis"]), (1, 50))
    self.assertEqual((scc12["ACCMode"], scc12["StopReq"], scc12["aReqValue"]), (0, 0, 0.))

  def test_not_engaged(self):
    scc11, scc12 = self.send(enabled=False, long_active=False)
    self.assertEqual((scc11["MainMode_ACC"], scc11["VSetDis"], scc12["ACCMode"]), (0, 0, 0))

  def test_longitudinal(self):
    _, scc12 = self.send()
    self.assertEqual((scc12["ACCMode"], scc12["StopReq"]), (1, 0))
    self.assertAlmostEqual(scc12["aReqValue"], 1.0, places=2)

  def test_stop_hold(self):
    _, scc12 = self.send(accel=-1.0, stop_req=True)
    self.assertEqual((scc12["ACCMode"], scc12["StopReq"]), (1, 1))
    # the stop hold keeps the command even when longitudinal drops for a moment (g_blinker command_active)
    _, scc12 = self.send(long_active=False, accel=-1.0, stop_req=True)
    self.assertEqual((scc12["ACCMode"], scc12["StopReq"]), (1, 1))

  def test_driver_brake_no_request(self):
    _, scc12 = self.send(accel=-2.0, braking=True)
    self.assertEqual((scc12["ACCMode"], scc12["aReqRaw"], scc12["aReqValue"]), (0, 0., 0.))

  def test_gas_override(self):
    _, scc12 = self.send(long_active=True, accel=0., override=True)
    self.assertEqual(scc12["ACCMode"], 2)

  def test_radar_display_not_latched(self):
    scc11, _ = self.send(lead=False)
    self.assertEqual((scc11["SCCInfoDisplay"], scc11["ObjValid"], scc11["ACC_ObjStatus"], scc11["ACC_ObjDist"]), (0, 0, 0, 0))
    scc11, _ = self.send(lead=True)
    self.assertEqual((scc11["ObjValid"], scc11["ACC_ObjStatus"]), (1, 1))
    self.assertAlmostEqual(scc11["ACC_ObjDist"], 12.0, places=1)

  def test_radar_aeb_no_scc12(self):
    _, scc12 = self.send(scc12=dict(SCC12, AEB_CmdAct=1))
    self.assertIsNone(scc12)

  def test_standstill_request(self):
    f = hyundaican.should_request_scc_standstill
    self.assertFalse(f(True, False, 2.0))       # still rolling to the stop
    self.assertTrue(f(True, True, 0.))          # stopped
    self.assertTrue(f(True, False, 0.2, True))  # latched through a creep
    self.assertFalse(f(False, True, 0., True))  # stopping ended


if __name__ == "__main__":
  unittest.main()


class TestDhLongitudinalOn(unittest.TestCase):
  """g_blinker resolve_scc_bus_and_long_control: with the SCC harness (radar on bus 2) openpilot drives longitudinally,
  no toggle"""
  def params(self, harness, alpha):
    from opendbc.car import gen_empty_fingerprint
    from opendbc.car.hyundai.interface import CarInterface
    fp = gen_empty_fingerprint()
    fp[0][0x4F1] = 4
    fp[2 if harness else 0].update({0x420: 8, 0x421: 8})
    return CarInterface.get_params(CAR.HYUNDAI_GENESIS, fp, [], alpha_long=alpha, is_release=False, docs=False)

  def test_harness_always_long(self):
    from opendbc.car.hyundai.values import HyundaiSafetyFlags
    for alpha in (False, True):
      CP = self.params(True, alpha)
      self.assertTrue(CP.openpilotLongitudinalControl)
      self.assertFalse(CP.pcmCruise)
      self.assertFalse(CP.alphaLongitudinalAvailable)  # no toggle in the settings
      self.assertTrue(CP.safetyConfigs[-1].safetyParam & HyundaiSafetyFlags.LONG)

  def test_no_harness_stock(self):
    self.assertFalse(self.params(False, True).openpilotLongitudinalControl)
