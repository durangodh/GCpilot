import os
import tempfile
import unittest

from opendbc.can.packer import CANPacker
from s20.hud.cluster_can import ClusterCan, merge, DBC


class TestClusterCan(unittest.TestCase):
  def setUp(self):
    self.p = CANPacker(DBC)
    self.c = ClusterCan(sock=object())
    self.tmp = tempfile.TemporaryDirectory()
    self.c.lamp_log = os.path.join(self.tmp.name, "lamp_signals.log")

  def tearDown(self):
    self.tmp.cleanup()

  def frames(self, t, msgs):
    out = []
    for name, vals, bus in msgs:
      addr, dat, _ = self.p.make_can_msg(name, bus, vals)
      out.append((addr, dat, bus))
    return [(t, out)]

  def test_lamp_signals_logged_on_change(self):
    self.c.update(self.frames(1_000_000_000, [("CGW1", {"CF_Gway_LightSwState": 2, "CF_Gway_HeadLampLow": 0}, 0)]))
    self.c.update(self.frames(1_100_000_000, [("CGW1", {"CF_Gway_LightSwState": 2, "CF_Gway_HeadLampLow": 0}, 0)]))
    self.c.update(self.frames(1_200_000_000, [("CGW1", {"CF_Gway_LightSwState": 3, "CF_Gway_HeadLampLow": 1}, 0)]))
    with open(self.c.lamp_log) as f:
      lines = f.read().splitlines()
    self.assertEqual(len(lines), 2)  # once per change
    self.assertIn("LightSwState=2", lines[0])
    self.assertIn("HeadLampLow=0", lines[0])
    self.assertIn("AvTail=-", lines[0])  # CGW2 not received yet
    self.assertIn("LightSwState=3", lines[1])
    self.assertIn("HeadLampLow=1", lines[1])

  def test_low_beam_ignores_night_only_signals(self):
    # AUTO at night, then switched OFF by hand: lamps off but AvTail/IntTailAct stay on
    self.c.update(self.frames(1_000_000_000, [("CGW1", {"CF_Gway_HeadLampLow": 0}, 0),
                                              ("CGW2", {"CF_Gway_AvTail": 1, "CF_Gway_IntTailAct": 1}, 0)]))
    self.assertFalse(self.c.fields()["lowBeam"])
    self.c.update(self.frames(1_100_000_000, [("CGW1", {"CF_Gway_HeadLampLow": 1}, 0),
                                              ("CGW2", {"CF_Gway_AvTail": 1, "CF_Gway_IntTailAct": 1}, 0)]))
    self.assertTrue(self.c.fields()["lowBeam"])
    self.c.update(self.frames(1_200_000_000, [("CGW1", {"CF_Gway_HeadLampLow": 0}, 0),
                                              ("CGW2", {"CF_Gway_ExtTailAct": 1}, 0)]))
    self.assertTrue(self.c.fields()["lowBeam"])  # tail lamps on (position switch) still shows the icon

  def test_nothing_seen_is_unknown(self):
    f = self.c.fields()
    self.assertNotIn("doors", f)
    self.assertNotIn("rpm", f)
    self.assertFalse(f["parkingSensors"]["valid"])

  def test_blind_spot(self):
    self.c.update(self.frames(1_000_000_000, [("LCA11", {"CF_Lca_IndLeft": 1, "CF_Lca_IndRight": 0, "CF_Lca_Stat": 1}, 0)]))
    f = self.c.fields()
    self.assertTrue(f["leftBsd"])
    self.assertFalse(f["rightBsd"])
    self.assertFalse(f["blindSpotSystemFault"])

  def test_dh_cluster(self):
    self.c.update(self.frames(1_000_000_000, [
      ("CGW1", {"CF_Gway_DrvDrSw": 1, "CF_Gway_HeadLampHigh": 1, "CF_Gway_WiperIntSw": 1, "CF_Gway_DrvSeatBeltSw": 1}, 0),
      ("CGW2", {"CF_Gway_RRDrSw": 1}, 0),
      ("CGW4", {"CF_Gway_AstWdwStat": 1}, 0),
      ("CLU12", {"CF_Clu_Odometer": 123456}, 0),
      ("CLU13", {"CF_Clu_DTE": 420, "CF_Clu_FuelDispLvl": 20, "CF_Clu_LowfuelWarn": 0}, 0),
      ("DATC11", {"CR_Datc_OutTempC": 12.5}, 0),
      ("EMS_366", {"N": 750}, 0),
      ("EMS12", {"TEMP_ENG": 88}, 0),
      ("EMS19", {"CR_Ems_EngOilTemp": 95, "BAT_LAMP_STAT": 0}, 0),
      ("LVR11", {"CF_Lvr_GearInf": 5}, 0),
      ("TCS13", {"PBRAKE_ACT": 1}, 0),
      ("PAS11", {"CF_Gway_PASSystemOn": 1, "CF_Gway_PASDisplayRCTR": 3}, 0),
      ("SCC12", {"AEB_Failinfo": 1}, 2),
    ]))
    f = self.c.fields()
    self.assertEqual(f["doors"], {"fl": True, "fr": False, "rl": False, "rr": True, "trunk": False, "hood": False})
    self.assertTrue(f["windows"]["fr"] and not f["windows"]["fl"])
    self.assertTrue(f["highBeam"])
    self.assertEqual(f["wiperMode"], 2)
    self.assertFalse(f["seatbeltUnlatched"])
    self.assertEqual(f["odometer"], 123456)
    self.assertEqual((f["distanceToEmpty"], f["fuelLevel"], f["lowFuelWarning"]), (420, 20, False))
    self.assertEqual(f["outsideTemp"], 12.5)
    self.assertEqual(f["rpm"], 750)
    self.assertEqual(f["system"]["engineTemp"], 95)
    self.assertAlmostEqual(f["system"]["coolantTemp"], 88, delta=0.8)  # TEMP_ENG is 0.75 °C steps
    self.assertEqual(f["gearStep"], 5)
    self.assertTrue(f["parkingBrake"])
    self.assertTrue(f["parkingSensors"]["valid"])
    self.assertEqual(f["parkingSensors"]["rc"], 3)
    self.assertTrue(f["aebSystemFault"])
    # PAS11 stops: 1 s later it is no longer valid
    self.c.update(self.frames(2_500_000_000, [("TCS13", {"PBRAKE_ACT": 0}, 0)]))
    f = self.c.fields()
    self.assertFalse(f["parkingSensors"]["valid"])
    self.assertFalse(f["parkingBrake"])
    pkt = merge({"system": {"cpu": 10, "engineTemp": None}, "rpm": -1}, f)
    self.assertEqual(pkt["system"], {"cpu": 10, **f["system"]})
    self.assertEqual(pkt["rpm"], 750)


if __name__ == "__main__":
  unittest.main()
